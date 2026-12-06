"""Coordinateur de mise à jour."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_SCAN_INTERVAL,
    COMMAND_SETTLE_DELAY,
    CONF_MIN_RESTART_DELAY,
    CONF_SCAN_INTERVAL_OFF,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_MIN_RESTART_DELAY,
    DEFAULT_SCAN_INTERVAL_OFF,
    DOMAIN,
)
from .protocol import (
    PARAM_ECO,
    PARAM_POWER,
    PARAM_SETPOINT,
    POWER_OFF,
    POWER_ON,
    MaestroInfo,
)
from .transport import MaestroError, MaestroTransport

_LOGGER = logging.getLogger(__name__)

type MaestroConfigEntry = ConfigEntry[MaestroCoordinator]


CONTROL_DISABLED_MESSAGE = (
    "Pilotage par Home Assistant coupé : utilise l'appli MCZ, ou réactive "
    "l'interrupteur « Pilotage par Home Assistant »"
)


class MaestroCoordinator(DataUpdateCoordinator[MaestroInfo]):
    """Lit l'état du poêle à un rythme adaptatif.

    - poêle allumé ou en transition (allumage, extinction, alarme…) : intervalle
      « actif » (5 min par défaut) ;
    - poêle éteint (code 0) : intervalle « éteint » (30 min par défaut).
    En cas d'échec, l'intervalle en cours est conservé.
    """

    config_entry: MaestroConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: MaestroConfigEntry, transport: MaestroTransport
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
            ),
        )
        self.transport = transport
        self.command_settle_delay: float = COMMAND_SETTLE_DELAY
        self.min_restart_delay = timedelta(
            minutes=entry.options.get(CONF_MIN_RESTART_DELAY, DEFAULT_MIN_RESTART_DELAY)
        )
        # Thermostat (renseigné par la plateforme climate, utilisé par le
        # bouton Boost).
        self.climate: Any = None
        # Interrupteur « Pilotage par Home Assistant » : coupé, plus aucune
        # écriture vers le poêle (l'appli MCZ reprend la main), lecture seule.
        self.control_enabled: bool = True
        # Dernière variation de la sonde sans fil (télécommande), pour l'alerte.
        self.remote_probe_changed_at: datetime | None = None
        # Heure de la dernière extinction vue ou demandée (garde-fou rallumage).
        self.last_shutdown: datetime | None = None
        self.active_interval = timedelta(
            seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        self.off_interval = timedelta(
            seconds=entry.options.get(CONF_SCAN_INTERVAL_OFF, DEFAULT_SCAN_INTERVAL_OFF)
        )

    async def _async_update_data(self) -> MaestroInfo:
        try:
            info = await self.transport.async_get_info()
        except MaestroError as err:
            raise UpdateFailed(str(err)) from err
        previous = self.data
        # Sonde figée : seules les heures poêle allumé comptent (une pièce
        # stable la nuit, poêle éteint, n'est pas une panne).
        if (
            previous is None
            or not info.is_heating
            or info.remote_probe_temperature != previous.remote_probe_temperature
        ):
            self.remote_probe_changed_at = dt_util.utcnow()
        if info.has_alarm:
            # Arrêt sur alarme, même survenu pendant une extinction : pas de
            # délai minimal, seules les extinctions normales le lancent (RM-64).
            self.last_shutdown = None
        elif (
            info.is_shutting_down_or_off
            and previous is not None
            and not previous.is_shutting_down_or_off
            and not previous.has_alarm
        ):
            self.last_shutdown = dt_util.utcnow()
        # Le prochain rafraîchissement est planifié après ce retour, avec ce
        # nouvel intervalle.
        self.update_interval = self.off_interval if info.is_off else self.active_interval
        _LOGGER.debug(
            "Lecture : état %s (%s), consigne %s °C, pièce %s °C, éco %s, "
            "dynamique %s, puissance %s, sonde %s °C, dernière extinction %s, "
            "prochaine lecture dans %d s",
            info.state_code,
            info.state,
            info.target_temperature,
            info.ambient_temperature,
            "oui" if info.eco_mode else "non",
            "oui" if info.dynamic_mode else "non",
            info.power_level,
            info.remote_probe_temperature,
            self.last_shutdown.isoformat() if self.last_shutdown else "inconnue",
            self.update_interval.total_seconds(),
        )
        return info

    async def async_send_command(self, param: int, value: int) -> None:
        """Envoie une commande, laisse le poêle l'appliquer, puis relit."""
        if not self.control_enabled:
            raise HomeAssistantError(CONTROL_DISABLED_MESSAGE)
        try:
            await self.transport.async_write(param, value)
        except MaestroError as err:
            raise HomeAssistantError(f"Commande refusée ou non transmise : {err}") from err
        await asyncio.sleep(self.command_settle_delay)
        await self.async_refresh_after_command()
        self._check_command_effect(param, value)

    def _check_command_effect(self, param: int, value: int) -> None:
        """Avertit si la relecture ne montre pas l'effet de la commande.

        Une commande sans accusé est considérée comme partie : c'est ici qu'on
        voit si le poêle l'a vraiment appliquée. Pas de renvoi automatique.
        """
        if not self.last_update_success or self.data is None:
            return  # relecture impossible : rien à conclure
        info = self.data
        if param == PARAM_SETPOINT:
            applied = round(info.target_temperature * 2) == value
            what = f"consigne {value / 2:g} °C"
        elif param == PARAM_ECO:
            applied = info.eco_mode == bool(value)
            what = "mode éco " + ("activé" if value else "désactivé")
        elif param == PARAM_POWER and value == POWER_ON:
            applied = not info.is_off
            what = "allumage"
        elif param == PARAM_POWER and value == POWER_OFF:
            applied = info.is_shutting_down_or_off
            what = "extinction"
        else:
            return  # mode dynamique : vérifié par le thermostat ; reset : non vérifiable
        if applied:
            return
        message = f"Commande sans effet sur le poêle : {what} (relecture inchangée)"
        _LOGGER.warning(message)
        self.hass.bus.async_fire(
            "logbook_entry", {"name": "Poêle MCZ", "message": message, "domain": DOMAIN}
        )

    def restart_allowed_at(self) -> datetime | None:
        """Heure avant laquelle un rallumage est refusé (None = autorisé)."""
        if self.last_shutdown is None or not self.min_restart_delay:
            return None
        allowed = self.last_shutdown + self.min_restart_delay
        return allowed if dt_util.utcnow() < allowed else None

    async def async_refresh_after_command(self) -> None:
        """Pour la phase 3 : relecture immédiate et retour au rythme actif."""
        self.update_interval = self.active_interval
        await self.async_refresh()
