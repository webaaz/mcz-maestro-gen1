"""Thermostat du poêle.

Deux façons de mesurer :
- sans thermomètre de zone configuré : la consigne est transmise telle quelle
  au poêle, qui régule sur sa propre sonde ;
- avec des thermomètres de zone (options de l'intégration) : la température
  affichée est leur moyenne, la consigne est la température voulue dans la
  zone, et l'intégration corrige lentement la consigne du poêle
  (voir regulation.py).

Presets :
- Éco : Eco stop du poêle. Avec des thermomètres de zone (0.3.0), c'est la
  zone qui décide de chauffer ou d'arrêter (hystérésis 1 °C) ; la consigne
  envoyée place la sonde du poêle sous ou au-dessus de la consigne, et le
  poêle exécute (RM-66 à RM-71) ;
- Confort : le poêle tourne en continu et choisit lui-même sa puissance
  (mode dynamique, réglé au poêle) ; HA ne fait que corriger sa consigne
  d'après la zone. Aucune commande de puissance n'est envoyée ;
- Boost : consigne relevée pour une durée limitée (le mode dynamique monte
  la puissance), puis retour automatique au mode et à la consigne d'avant (ou à ceux que le planning a fixés entre
  temps).

Marche/arrêt : le thermostat est l'interrupteur général.
- Thermostat en Arrêt (choix fait dans HA) : poêle éteint, et le planning ne
  le rallume pas (il peut toujours changer la consigne).
- Thermostat en Chauffe : à chaque début de créneau du planning (consigne
  envoyée, sans hvac_mode : Scheduler transforme un hvac_mode « heat » en
  set_hvac_mode, ce qui annulait l'Arrêt), si le poêle est éteint, y compris depuis
  le panneau ou l'appli, il est rallumé. Le délai minimal après une
  extinction est respecté (rallumage différé), et une extinction en cours
  n'est jamais interrompue. La veille de l'Eco stop n'est pas un arrêt : le
  poêle s'y rallume seul, HA ne force rien.
- Poêle allumé depuis le panneau ou l'appli alors que le thermostat est en
  Arrêt : le thermostat repasse en Chauffe.
- Alarme : le thermostat passe en Arrêt (planning suspendu, boost annulé),
  pour qu'aucun créneau ne rallume un poêle à vérifier (brasero plein de
  granulés après un échec d'allumage…). On le remet en Chauffe à la main.
Hors mode éco, la régulation de zone n'allume ni n'éteint jamais le poêle.
En mode éco, la zone peut l'allumer s'il est éteint (délai minimal respecté),
et l'éteint s'il chauffe encore 45 min après une décision d'arrêt.

Mode dynamique : quand HA pilote (coupe-circuit allumé, pas d'alarme), un
poêle vu en mode manuel est remis en dynamique (profil 149 = 1) ; s'il refuse,
avertissement unique, sans insister.

Redémarrage de HA : l'heure de la dernière extinction et un rallumage différé
sont restaurés (rallumage immédiat si son heure est passée pendant l'arrêt).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    PRESET_BOOST,
    PRESET_COMFORT,
    PRESET_ECO,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import (
    ATTR_TEMPERATURE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util

from .alarms import alarm_info
from .const import (
    BOOST_MIN_OFFSET,
    BOOST_MINUTES,
    CONF_BOOST_DELTA,
    CONF_TEMPERATURE_SENSORS,
    DEFAULT_BOOST_DELTA,
    DOMAIN,
)
from .coordinator import CONTROL_DISABLED_MESSAGE, MaestroConfigEntry, MaestroCoordinator
from .entity import MaestroEntity
from .protocol import (
    PARAM_ECO,
    PARAM_POWER,
    PARAM_PROFILE,
    PROFILE_DYNAMIC,
    PARAM_SETPOINT,
    POWER_OFF,
    POWER_ON,
    SETPOINT_MAX,
    SETPOINT_MIN,
    setpoint_value,
)
from .regulation import (
    ECO_STOP_TIMEOUT,
    OFFSET_MAX,
    OFFSET_MIN,
    REGULATION_INTERVAL,
    STOVE_SETPOINT_MAX,
    STOVE_SETPOINT_MIN,
    eco_stove_setpoint,
    next_offset,
    stove_setpoint,
    zone_demand,
    zone_mean,
)

_LOGGER = logging.getLogger(__name__)

# États où le poêle est « en route » du point de vue de l'utilisateur :
# allumage, chauffe, stabilisation, veille éco, nettoyages en marche…
_RUNNING_CODES = frozenset({*range(1, 16), 30, 31, 42, 43, 44, 45, 46, 48, 49})

ATTR_OFFSET = "regulation_offset"
ATTR_STOVE_SETPOINT = "stove_setpoint"
ATTR_STOVE_PROBE = "stove_probe_temperature"
ATTR_ZONE_SENSORS = "zone_sensors"
ATTR_ZONE_DEMAND = "zone_demand"  # mode éco : "heat" ou "stop"
ATTR_BOOST_UNTIL = "boost_until"
ATTR_BOOST_BASE = "boost_base_target"
ATTR_BOOST_PREV_ECO = "boost_previous_eco"
ATTR_BOOST_PREV_OFF = "boost_previous_off"
ATTR_BOOST_PREV_ENABLED = "boost_previous_thermostat_on"
ATTR_RELIGHT_AT = "relight_scheduled_at"
ATTR_LAST_SHUTDOWN = "last_shutdown"
ATTR_HA_PRESET = "ha_preset"

# Nouvel essai de rallumage quand le poêle est encore en extinction.
RELIGHT_RETRY = timedelta(minutes=15)
# Un démarrage du poêle moins de 30 min après un allumage demandé par HA vient
# de HA ; au-delà, il vient du panneau ou de l'appli (RM-73).
EXTERNAL_RELIGHT_WINDOW = timedelta(minutes=30)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MaestroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    opts = entry.options
    climate = MaestroClimate(entry.runtime_data, list(opts.get(CONF_TEMPERATURE_SENSORS, [])))
    climate.boost_delta = float(opts.get(CONF_BOOST_DELTA, DEFAULT_BOOST_DELTA))
    async_add_entities([climate])


class MaestroClimate(MaestroEntity, ClimateEntity, RestoreEntity):
    _attr_name = None  # entité principale : prend le nom de l'appareil
    _attr_translation_key = "poele"  # icônes des presets : icons.json
    _attr_hvac_modes = [HVACMode.HEAT, HVACMode.OFF]
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 0.5
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
        | ClimateEntityFeature.PRESET_MODE
    )
    _attr_preset_modes = [PRESET_ECO, PRESET_COMFORT, PRESET_BOOST]

    def __init__(self, coordinator: MaestroCoordinator, zone_sensors: list[str]) -> None:
        super().__init__(coordinator, "climate")
        coordinator.climate = self
        self._zone_sensors = zone_sensors
        # Mode éco piloté par la zone (RM-66 à RM-71).
        self._demand: bool | None = None  # True = chauffe, False = arrêt
        self._stop_deadline: datetime | None = None  # arrêt de secours (RM-70)
        self._eco_sent: float | None = None  # dernière consigne envoyée par la zone
        self._removed = False  # entité retirée : plus aucune action différée
        self._zone_ignition_at: datetime | None = None  # dernier allumage demandé
        self._ha_ignition_at: datetime | None = None  # dernier allumage par HA (RM-73)
        self._ha_preset: str | None = None  # dernier preset Éco/Confort choisi dans HA (RM-73)
        self._last_eco: bool | None = None  # mode éco à la lecture précédente (RM-74)
        self._drive_lock = asyncio.Lock()
        self._zone_target: float | None = None
        self._offset = 0.0
        # Boost (voir async_start_boost).
        self.boost_delta = DEFAULT_BOOST_DELTA
        self.boost_until: datetime | None = None
        self._boost_base: float | None = None
        self._boost_prev_eco = False
        self._boost_prev_off = False
        self._boost_prev_enabled = True
        self._boost_unsub: CALLBACK_TYPE | None = None
        # Interrupteur général (voir la docstring du module).
        self._enabled: bool | None = None
        self._last_running: bool | None = None
        self._last_alarm: bool | None = None
        self._dynamic_pending = False  # passage en dynamique en cours
        self._dynamic_refused = False  # le poêle a refusé : on n'insiste pas
        self._relight_at: datetime | None = None
        self._relight_unsub: CALLBACK_TYPE | None = None

    # --- Mise en route -------------------------------------------------------

    @property
    def min_temp(self) -> float:
        # Mode zone : seulement ce que le poêle peut recevoir (RM-63).
        return STOVE_SETPOINT_MIN if self._zone_mode else SETPOINT_MIN

    @property
    def max_temp(self) -> float:
        return STOVE_SETPOINT_MAX if self._zone_mode else SETPOINT_MAX

    @property
    def _zone_mode(self) -> bool:
        return bool(self._zone_sensors)

    def _zone_temperature(self) -> float | None:
        values: list[float] = []
        for entity_id in self._zone_sensors:
            state = self.hass.states.get(entity_id)
            if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                continue
            try:
                values.append(float(state.state))
            except ValueError:
                continue
        return zone_mean(values)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state in (HVACMode.HEAT, HVACMode.OFF):
            self._enabled = last.state == HVACMode.HEAT
        else:
            self._enabled = self._stove_running
        self._last_running = self._stove_running
        self._last_alarm = self.coordinator.data.has_alarm
        self._last_eco = self.coordinator.data.eco_mode
        if last is not None:
            if (preset := last.attributes.get(ATTR_HA_PRESET)) in (PRESET_ECO, PRESET_COMFORT):
                self._ha_preset = preset
            self._restore_boost(last.attributes)
            self._restore_relight(last.attributes)
        self.async_on_remove(self._cancel_boost_timer)
        self.async_on_remove(self._cancel_relight)
        self.async_on_remove(self._mark_removed)
        if not self._zone_mode:
            return
        if last is not None:
            if (t := last.attributes.get(ATTR_TEMPERATURE)) is not None:
                self._zone_target = min(self.max_temp, max(self.min_temp, float(t)))
            # Plafonné : une correction restaurée d'avant la 0.2.1 (±4) dépasserait.
            self._offset = min(OFFSET_MAX, max(OFFSET_MIN, float(last.attributes.get(ATTR_OFFSET, 0.0))))
        if self._zone_target is None:
            self._zone_target = self.coordinator.data.target_temperature
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, self._zone_sensors, self._async_zone_changed
            )
        )
        self.async_on_remove(
            async_track_time_interval(self.hass, self._async_regulate, REGULATION_INTERVAL)
        )

    def _restore_relight(self, attrs: dict[str, Any]) -> None:
        """Délai minimal et rallumage différé survivent à un redémarrage de HA."""
        if self.coordinator.last_shutdown is None and (
            shutdown := dt_util.parse_datetime(str(attrs.get(ATTR_LAST_SHUTDOWN, "")))
        ):
            self.coordinator.last_shutdown = shutdown
        when = dt_util.parse_datetime(str(attrs.get(ATTR_RELIGHT_AT, "")))
        if when is None or not self._enabled:
            return
        # Heure passée pendant l'arrêt de HA : rallumage dès maintenant.
        self._schedule_relight(max(when, dt_util.utcnow()))

    def _restore_boost(self, attrs: dict[str, Any]) -> None:
        until = attrs.get(ATTR_BOOST_UNTIL)
        if not until or attrs.get(ATTR_BOOST_BASE) is None:
            return
        self.boost_until = dt_util.parse_datetime(str(until))
        if self.boost_until is None:
            return
        self._boost_base = float(attrs[ATTR_BOOST_BASE])
        self._boost_prev_eco = bool(attrs.get(ATTR_BOOST_PREV_ECO, False))
        self._boost_prev_off = bool(attrs.get(ATTR_BOOST_PREV_OFF, False))
        self._boost_prev_enabled = bool(attrs.get(ATTR_BOOST_PREV_ENABLED, True))
        # Boost encore en cours : on replanifie la fin ; sinon on le termine.
        self._boost_unsub = async_track_point_in_utc_time(
            self.hass,
            self._async_boost_timer_fired,
            max(self.boost_until, dt_util.utcnow()),
        )

    @callback
    def _mark_removed(self) -> None:
        self._removed = True

    @callback
    def _cancel_boost_timer(self) -> None:
        if self._boost_unsub is not None:
            self._boost_unsub()
            self._boost_unsub = None

    @callback
    def _async_zone_changed(self, event: Event[EventStateChangedData]) -> None:
        self.async_write_ha_state()
        self._schedule_eco_drive()

    def _log(self, message: str) -> None:
        """Entrée dans le journal de bord (logbook) de Home Assistant."""
        _LOGGER.info(message)
        self.hass.bus.async_fire(
            "logbook_entry",
            {
                "name": "Poêle MCZ",
                "message": message,
                "domain": DOMAIN,
                "entity_id": self.entity_id,
            },
        )

    # --- Marche/arrêt ----------------------------------------------------------

    @property
    def _stove_running(self) -> bool:
        return self.coordinator.data.state_code in _RUNNING_CODES

    @callback
    def _handle_coordinator_update(self) -> None:
        alarm = self.coordinator.data.has_alarm
        if alarm and self._last_alarm is False:
            self._on_alarm()
        self._last_alarm = alarm
        running = self._stove_running
        if running and self._last_running is False:
            self._on_stove_started()
        self._last_running = running
        eco = self.coordinator.data.eco_mode
        if self._last_eco and not eco:
            self._on_left_eco()
        self._last_eco = eco
        self._check_dynamic_mode()
        super()._handle_coordinator_update()
        self._schedule_eco_drive()

    @callback
    def _on_stove_started(self) -> None:
        """Le poêle vient de repartir. Sans allumage récent de HA, la relance
        vient du panneau ou de l'appli : thermostat sur Chauffe et preset
        choisi dans HA rétabli, l'éco sans preset connu (RM-73), sauf pilotage
        coupé, alarme ou boost."""
        now = dt_util.utcnow()
        if self._ha_ignition_at is not None and now - self._ha_ignition_at < EXTERNAL_RELIGHT_WINDOW:
            return  # allumage demandé par HA : le mode choisi dans HA est gardé
        if self._enabled is False:
            self._enabled = True
            self._log(
                "Poêle allumé depuis le panneau ou l'appli : thermostat repassé en Chauffe"
            )
        info = self.coordinator.data
        wanted_eco = self._ha_preset != PRESET_COMFORT
        if (
            info.eco_mode == wanted_eco
            or not self.coordinator.control_enabled
            or info.has_alarm
            or self.is_boosting
        ):
            return
        if wanted_eco:
            self._log("Poêle relancé hors de HA sans le mode éco : retour en éco")
        else:
            self._log("Poêle relancé hors de HA en mode éco : retour en Confort")
        self.hass.async_create_task(self._async_restore_preset(wanted_eco))

    async def _async_restore_preset(self, eco: bool) -> None:
        try:
            await self.coordinator.async_send_command(PARAM_ECO, 1 if eco else 0)
        except HomeAssistantError as err:
            _LOGGER.warning("Retour du poêle au preset choisi dans HA impossible : %s", err)

    @callback
    def _on_left_eco(self) -> None:
        """Le poêle vient de quitter l'éco : la consigne de la zone remplace
        celle de la décision éco (16 °C pour un arrêt), sans attendre la
        combustion (RM-74)."""
        if (
            not self._zone_mode
            or self._zone_target is None
            or not self.coordinator.control_enabled
            or not self._enabled
            or self.is_boosting
            or self.coordinator.data.has_alarm
        ):
            return
        self.hass.async_create_task(self._async_apply_comfort())

    async def _async_apply_comfort(self) -> None:
        async with self._drive_lock:
            if self._removed or self.coordinator.data.eco_mode or self.is_boosting:
                return
            self._offset = 0.0
            self._eco_sent = None
            self._stop_deadline = None
            self._log(f"Passage en Confort : consigne {self._zone_target} °C renvoyée")
            try:
                await self._async_apply_stove_setpoint()
                await self._async_ensure_running("passage en Confort")
            except HomeAssistantError as err:
                _LOGGER.warning("Consigne de Confort non envoyée : %s", err)
            self.async_write_ha_state()

    # --- Mode dynamique --------------------------------------------------------

    @callback
    def _check_dynamic_mode(self) -> None:
        """HA ne règle que la consigne : la puissance doit rester au mode
        dynamique du poêle. Repassé en manuel (appli, panneau), on le remet en
        dynamique, sauf pilotage coupé ou alarme, et sans insister s'il refuse.
        """
        info = self.coordinator.data
        if info.dynamic_mode:
            self._dynamic_refused = False
            return
        if (
            not self.coordinator.control_enabled
            or info.has_alarm
            or self._dynamic_refused
            or self._dynamic_pending
        ):
            return
        self._dynamic_pending = True
        self.hass.async_create_task(self._async_impose_dynamic_mode())

    async def _async_impose_dynamic_mode(self) -> None:
        try:
            self._log(
                "Poêle en mode manuel : retour au mode dynamique (HA règle la "
                "consigne, le poêle choisit sa puissance)"
            )
            try:
                await self.coordinator.async_send_command(PARAM_PROFILE, PROFILE_DYNAMIC)
            except HomeAssistantError as err:
                _LOGGER.warning("Passage du poêle en mode dynamique impossible : %s", err)
                return
            if not self.coordinator.data.dynamic_mode:
                self._dynamic_refused = True
                message = (
                    "Le poêle refuse le mode dynamique : il reste en puissance "
                    "manuelle. Le remettre en dynamique depuis le panneau ou l'appli."
                )
                _LOGGER.warning(message)
                self._log(message)
        finally:
            self._dynamic_pending = False

    @callback
    def _on_alarm(self) -> None:
        """Alarme apparue : thermostat en Arrêt, planning suspendu, boost annulé."""
        info = alarm_info(self.coordinator.data.state_code)
        label = f"{info.code} – {info.label}" if info else "alarme"
        self._cancel_relight()
        if self.is_boosting:
            self._cancel_boost_timer()
            self.boost_until = None
            if self._boost_base is not None and self._zone_mode:
                self._zone_target = self._boost_base
            self._boost_base = None
            # Le capteur « fin du boost » peut avoir été mis à jour avant nous
            # dans ce même cycle : on le rafraîchit juste après.
            self.hass.loop.call_soon(self._notify_listeners)
        if self._enabled:
            self._enabled = False
            self._log(
                f"Alarme {label} : thermostat mis sur Arrêt, le planning ne rallumera "
                "pas le poêle. Remettre sur Chauffe après vérification."
            )

    @callback
    def _cancel_relight(self) -> None:
        if self._relight_unsub is not None:
            self._relight_unsub()
            self._relight_unsub = None
        self._relight_at = None

    @callback
    def _schedule_relight(self, when: datetime) -> None:
        self._cancel_relight()
        self._relight_at = when
        self._relight_unsub = async_track_point_in_utc_time(
            self.hass, self._async_relight_timer_fired, when
        )

    async def _async_relight_timer_fired(self, _now: datetime) -> None:
        self._relight_unsub = None
        self._relight_at = None
        try:
            await self._async_ensure_running("planning, après le délai minimal")
        except HomeAssistantError as err:
            _LOGGER.warning("Rallumage différé du poêle impossible : %s", err)
        self.async_write_ha_state()

    async def _async_ensure_running(self, reason: str) -> datetime | None:
        """Rallume le poêle s'il est éteint et que le thermostat est en Chauffe.

        Retourne l'heure d'un rallumage différé (délai minimal après une
        extinction, ou extinction encore en cours), None sinon.
        """
        self._cancel_relight()
        if not self._enabled or self.is_boosting or not self.coordinator.control_enabled:
            _LOGGER.debug(
                "Rallumage non demandé (%s) : thermostat %s, boost %s, pilotage %s",
                reason,
                "Chauffe" if self._enabled else "Arrêt",
                "oui" if self.is_boosting else "non",
                "actif" if self.coordinator.control_enabled else "coupé",
            )
            return None
        if self.coordinator.data.is_burning:
            return None  # en chauffe (lecture de moins de 5 min) : rien à faire
        if self._eco_driving and self._decide() is False:
            # Zone déjà chaude : un allumage repartirait aussitôt en Eco stop
            # (RM-69). La zone rallumera le poêle quand elle en aura besoin.
            _LOGGER.debug("Pas d'allumage (%s) : la zone n'a pas besoin de chauffe", reason)
            return None
        await self.coordinator.async_refresh()  # ne pas décider sur un état vieux de 30 min
        info = self.coordinator.data
        now = dt_util.utcnow()
        if info.state_code in (40, 41):  # extinction en cours : jamais interrompue
            when = self.coordinator.restart_allowed_at() or now + RELIGHT_RETRY
        elif not info.is_off:
            _LOGGER.debug("Pas de rallumage (%s) : poêle en état %s", reason, info.state)
            return None  # déjà en route (ou en alarme : on n'y touche pas)
        elif (when := self.coordinator.restart_allowed_at()) is None:
            self._log(f"Poêle éteint : rallumage ({reason})")
            self._ha_ignition_at = now
            await self.coordinator.async_send_command(PARAM_POWER, POWER_ON)
            return None
        local = dt_util.as_local(when).strftime("%H:%M")
        shutdown = self.coordinator.last_shutdown
        _LOGGER.debug(
            "Rallumage différé à %s : état %s, dernière extinction %s, délai minimal %d min",
            local,
            info.state,
            dt_util.as_local(shutdown).strftime("%H:%M") if shutdown else "inconnue",
            self.coordinator.min_restart_delay.total_seconds() // 60,
        )
        self._log(f"Poêle éteint : rallumage programmé à {local} ({reason})")
        self._schedule_relight(when)
        return when

    # --- Régulation de zone --------------------------------------------------

    async def _async_regulate(self, _now: datetime | None = None) -> None:
        """Un pas de régulation (appelé toutes les 15 min).

        Uniquement en combustion établie (puissance 1 à 5) : pendant
        l'allumage, la veille ou l'extinction, la zone ne reflète pas la
        consigne et corriger ferait dériver la correction. En mode éco, la
        correction n'est pas intégrale : c'est l'écart sonde du poêle / zone.
        """
        if self._zone_target is None:
            return
        if self._eco_driving:
            await self._async_drive_eco()
            return
        if not self.coordinator.control_enabled:
            _LOGGER.debug("Régulation ignorée : pilotage coupé")
            return
        info = self.coordinator.data
        if not info.is_burning:
            _LOGGER.debug("Régulation ignorée : poêle pas en chauffe (état %s)", info.state)
            return
        zone = self._zone_temperature()
        if zone is None:
            _LOGGER.debug("Régulation ignorée : aucun thermomètre disponible")
            return  # aucun thermomètre disponible : on ne touche à rien
        if info.eco_mode:
            # Mode éco hors pilotage par la zone (thermostat sur Arrêt, boost) :
            # pas de correction intégrale, elle se battrait avec l'Eco stop.
            _LOGGER.debug("Régulation ignorée : mode éco sans pilotage par la zone")
            return
        before = self._offset
        self._offset = next_offset(self._offset, self._zone_target, zone)
        _LOGGER.debug(
            "Régulation : zone %s °C, voulu %s °C, correction %s → %s, consigne poêle %s °C",
            zone,
            self._zone_target,
            before,
            self._offset,
            stove_setpoint(self._zone_target, self._offset),
        )
        await self._async_apply_stove_setpoint()
        self.async_write_ha_state()

    # --- Mode éco piloté par la zone (RM-66 à RM-71) ---------------------------

    @property
    def _eco_driving(self) -> bool:
        """La zone décide-t-elle de chauffer ou d'arrêter ?"""
        return (
            self._zone_mode
            and self._zone_target is not None
            and self.coordinator.control_enabled
            and bool(self._enabled)
            and not self.is_boosting
            and self.coordinator.data.eco_mode
        )

    def _decide(self) -> bool | None:
        """Décision chauffe/arrêt d'après la zone (None sans thermomètre)."""
        zone = self._zone_temperature()
        if zone is None or self._zone_target is None:
            return None
        previous = self._demand
        if previous is None:  # démarrage de HA : on garde ce que fait le poêle
            previous = self.coordinator.data.is_heating
        return zone_demand(previous, self._zone_target, zone)

    @callback
    def _schedule_eco_drive(self) -> None:
        if not self._eco_driving:
            # Hors pilotage (boost, confort…), d'autres écrivent la consigne : à
            # la reprise, celle de la zone sera renvoyée (RM-72).
            self._eco_sent = None
            return
        if self.hass is not None:
            self.hass.async_create_task(self._async_drive_eco())

    async def _async_drive_eco(self) -> None:
        """Réévalue la décision et l'applique (RM-66 à RM-70)."""
        async with self._drive_lock:
            if self._removed or not self._eco_driving:
                return
            demand = self._decide()
            if demand is None:
                _LOGGER.debug("Mode éco : aucun thermomètre disponible, rien n'est décidé")
                return
            assert self._zone_target is not None
            info = self.coordinator.data
            changed = demand != self._demand
            if changed:
                self._log(
                    f"Zone à {self._zone_temperature()} °C pour {self._zone_target} °C : "
                    + ("chauffe" if demand else "arrêt (Eco stop)")
                )
            self._demand = demand
            self._offset = 0.0
            try:
                await self._async_apply_eco_setpoint(demand, changed)
                if demand:
                    self._stop_deadline = None
                    await self._async_light_for_zone()
                else:
                    await self._async_check_stop_deadline()
            except HomeAssistantError as err:
                _LOGGER.warning("Pilotage du poêle par la zone impossible : %s", err)
            self.async_write_ha_state()

    async def _async_light_for_zone(self) -> None:
        """Zone froide, poêle éteint : allumage, au plus une demande toutes
        les 15 min (un poêle qui ne réagit pas n'est pas harcelé, RM-62)."""
        if not self.coordinator.data.is_off:
            self._zone_ignition_at = None
            return
        if self._relight_at is not None:
            return  # rallumage différé déjà programmé (délai minimal)
        now = dt_util.utcnow()
        if self._zone_ignition_at is not None and now - self._zone_ignition_at < RELIGHT_RETRY:
            return
        self._zone_ignition_at = now
        await self._async_ensure_running("zone froide")

    async def _async_apply_eco_setpoint(self, demand: bool, changed: bool) -> None:
        assert self._zone_target is not None
        info = self.coordinator.data
        current = info.target_temperature
        if demand:
            stale = current <= info.ambient_temperature  # il s'arrêterait seul
        else:
            stale = current > STOVE_SETPOINT_MIN
        if not (changed or stale):
            return
        wanted = eco_stove_setpoint(demand, self._zone_target, info.ambient_temperature)
        if round(wanted * 2) == round(current * 2):
            return
        if not changed and wanted == self._eco_sent:
            # Déjà envoyée et pas appliquée (signalé par RM-62) : on ne la
            # renvoie pas à chaque lecture, seulement au prochain changement.
            return
        self._eco_sent = wanted
        await self.coordinator.async_send_command(PARAM_SETPOINT, setpoint_value(wanted))

    async def _async_check_stop_deadline(self) -> None:
        """Arrêt décidé mais poêle toujours en chauffe 45 min après : extinction."""
        info = self.coordinator.data
        if not info.is_burning:
            self._stop_deadline = None
            return
        now = dt_util.utcnow()
        if self._stop_deadline is None:
            self._stop_deadline = now + ECO_STOP_TIMEOUT
            return
        if now < self._stop_deadline:
            return
        self._stop_deadline = None
        self._log(
            "Poêle toujours en chauffe 45 min après la décision d'arrêt : extinction"
        )
        self.coordinator.last_shutdown = now
        await self.coordinator.async_send_command(PARAM_POWER, POWER_OFF)

    async def _async_apply_stove_setpoint(self) -> None:
        assert self._zone_target is not None
        wanted = stove_setpoint(self._zone_target, self._offset)
        if round(wanted * 2) == round(self.coordinator.data.target_temperature * 2):
            return
        await self.coordinator.async_send_command(PARAM_SETPOINT, setpoint_value(wanted))

    async def _async_apply_target(self, temperature: float) -> None:
        """Applique une consigne (zone ou poêle selon le mode de mesure)."""
        temperature = min(self.max_temp, max(self.min_temp, round(temperature * 2) / 2))
        if self._zone_mode:
            self._zone_target = temperature
            if self._eco_driving:
                await self._async_drive_eco()  # la zone décide (RM-68)
                return
            await self._async_apply_stove_setpoint()
            return
        value = setpoint_value(temperature)
        if value != round(self.coordinator.data.target_temperature * 2):
            await self.coordinator.async_send_command(PARAM_SETPOINT, value)

    # --- Boost -----------------------------------------------------------------

    @property
    def is_boosting(self) -> bool:
        return self.boost_until is not None

    async def async_start_boost(self, minutes: int) -> None:
        """Démarre (ou prolonge) un boost de `minutes` minutes.

        Consigne + boost_delta, Eco stop coupé, correction
        avancée, et
        allumage si le poêle est éteint (demande explicite : passe outre le
        délai anti-rallumage, avec un avertissement). Une extinction en cours
        n'est jamais interrompue.
        """
        self._require_control()
        info = self.coordinator.data
        if info.is_shutting_down_or_off and info.state_code != 0:
            raise HomeAssistantError(
                "Extinction en cours : boost impossible tant que le poêle n'est pas "
                "complètement éteint"
            )
        if not self.is_boosting:
            base = self.target_temperature
            assert base is not None
            self._boost_base = base
            self._boost_prev_eco = info.eco_mode
            self._boost_prev_off = not self._stove_running
            self._boost_prev_enabled = bool(self._enabled)
        self._enabled = True
        self._cancel_relight()
        self._cancel_boost_timer()
        self.boost_until = dt_util.utcnow() + timedelta(minutes=minutes)
        self._boost_unsub = async_track_point_in_utc_time(
            self.hass, self._async_boost_timer_fired, self.boost_until
        )
        local_end = dt_util.as_local(self.boost_until).strftime("%H:%M")
        self._log(f"Boost jusqu'à {local_end}")
        self._eco_sent = None  # le boost écrit sa consigne (RM-72)
        self._notify_listeners()

        assert self._boost_base is not None
        if self._zone_mode:
            self._offset = max(self._offset, BOOST_MIN_OFFSET)
        await self._async_apply_target(self._boost_base + self.boost_delta)
        if self.coordinator.data.eco_mode:
            await self.coordinator.async_send_command(PARAM_ECO, 0)
        if self.coordinator.data.is_off:
            if self.coordinator.restart_allowed_at() is not None:
                self._log(
                    "Attention : rallumage forcé par le boost peu après une extinction"
                )
            self._ha_ignition_at = dt_util.utcnow()
            await self.coordinator.async_send_command(PARAM_POWER, POWER_ON)
        self._notify_listeners()

    async def async_stop_boost(self) -> None:
        """Termine le boost et revient au mode et à la consigne d'avant."""
        if not self.is_boosting:
            return
        self._cancel_boost_timer()
        self.boost_until = None
        base = self._boost_base
        self._boost_base = None
        self._log("Fin du boost : retour au mode et à la consigne précédents")
        self._notify_listeners()
        if base is not None:
            await self._async_apply_target(base)
        if self._boost_prev_eco and not self.coordinator.data.eco_mode:
            await self.coordinator.async_send_command(PARAM_ECO, 1)
        self._enabled = self._boost_prev_enabled
        # Éteint avant le boost ET thermostat sur Arrêt : on rééteint. Thermostat
        # sur Chauffe (poêle éteint par une alarme, un délai…) : il reste en route.
        if self._boost_prev_off and not self._boost_prev_enabled and self._stove_running:
            self.coordinator.last_shutdown = dt_util.utcnow()
            await self.coordinator.async_send_command(PARAM_POWER, POWER_OFF)
        self._notify_listeners()

    async def async_toggle_boost(self, minutes: int) -> None:
        if self.is_boosting:
            await self.async_stop_boost()
        else:
            await self.async_start_boost(minutes)

    async def _async_boost_timer_fired(self, _now: datetime) -> None:
        self._boost_unsub = None
        if not self.coordinator.control_enabled:
            # Pilotage coupé (p. ex. boost restauré au redémarrage) : rien
            # n'est envoyé, on oublie simplement le boost.
            self.async_control_disabled()
            return
        await self.async_stop_boost()

    @callback
    def _notify_listeners(self) -> None:
        """Met à jour cette entité et celles qui affichent le boost."""
        self.coordinator.async_update_listeners()

    # --- État ----------------------------------------------------------------

    @property
    def hvac_mode(self) -> HVACMode:
        enabled = self._stove_running if self._enabled is None else self._enabled
        return HVACMode.HEAT if enabled else HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction:
        info = self.coordinator.data
        if info.is_heating:
            return HVACAction.HEATING
        if self._stove_running:
            return HVACAction.IDLE
        return HVACAction.OFF

    @property
    def preset_mode(self) -> str:
        if self.is_boosting:
            return PRESET_BOOST
        return PRESET_ECO if self.coordinator.data.eco_mode else PRESET_COMFORT

    @property
    def current_temperature(self) -> float | None:
        if self._zone_mode:
            return self._zone_temperature()
        return self.coordinator.data.ambient_temperature

    @property
    def target_temperature(self) -> float | None:
        if self._zone_mode:
            return self._zone_target
        return self.coordinator.data.target_temperature

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        info = self.coordinator.data
        attrs: dict[str, Any] = {
            "ha_control": self.coordinator.control_enabled,
            ATTR_HA_PRESET: self._ha_preset,
            ATTR_STOVE_SETPOINT: info.target_temperature,
            ATTR_STOVE_PROBE: info.ambient_temperature,
        }
        if (allowed := self.coordinator.restart_allowed_at()) is not None:
            attrs["restart_blocked_until"] = allowed.isoformat()
        if self.coordinator.last_shutdown is not None:
            attrs[ATTR_LAST_SHUTDOWN] = self.coordinator.last_shutdown.isoformat()
        if self.boost_until is not None:
            attrs[ATTR_BOOST_UNTIL] = self.boost_until.isoformat()
            attrs[ATTR_BOOST_BASE] = self._boost_base
            attrs[ATTR_BOOST_PREV_ECO] = self._boost_prev_eco
            attrs[ATTR_BOOST_PREV_OFF] = self._boost_prev_off
            attrs[ATTR_BOOST_PREV_ENABLED] = self._boost_prev_enabled
        if self._relight_at is not None:
            attrs[ATTR_RELIGHT_AT] = self._relight_at.isoformat()
        if self._zone_mode:
            attrs[ATTR_OFFSET] = self._offset
            attrs[ATTR_ZONE_SENSORS] = self._zone_sensors
            if self._eco_driving and self._demand is not None:
                attrs[ATTR_ZONE_DEMAND] = "heat" if self._demand else "stop"
        return attrs

    # --- Commandes -----------------------------------------------------------

    def _require_control(self) -> None:
        if not self.coordinator.control_enabled:
            raise HomeAssistantError(CONTROL_DISABLED_MESSAGE)

    @callback
    def async_control_disabled(self) -> None:
        """Pilotage coupé : on oublie boost et rallumage, sans rien envoyer.

        Le poêle reste dans l'état où il est ; l'appli MCZ reprend la main.
        """
        self._cancel_relight()
        if self.is_boosting:
            self._cancel_boost_timer()
            self.boost_until = None
            if self._boost_base is not None and self._zone_mode:
                self._zone_target = self._boost_base
            self._boost_base = None
            self._enabled = self._boost_prev_enabled
        if self._zone_mode:
            self._offset = 0.0
        self._log(
            "Pilotage par Home Assistant coupé : plus aucune commande envoyée, "
            "l'appli MCZ a la main"
        )
        self._notify_listeners()

    async def async_control_enabled(self) -> None:
        """Pilotage rétabli : HA reprend la main tout de suite.

        Renvoie la consigne de HA au poêle et, si le thermostat est sur
        Chauffe, le rallume (en respectant le délai minimal après une
        extinction et sans jamais interrompre une extinction en cours).
        Thermostat sur Arrêt : on ne rallume pas, mais on n'éteint pas non
        plus un poêle allumé depuis l'appli entre-temps.
        """
        self._log("Pilotage par Home Assistant rétabli : HA reprend la main")
        try:
            await self.coordinator.async_refresh()
            if self._enabled and self.target_temperature is not None:
                await self._async_apply_target(self.target_temperature)
            await self._async_ensure_running("reprise du pilotage")
        except HomeAssistantError as err:
            _LOGGER.warning("Reprise du pilotage du poêle incomplète : %s", err)
        self._notify_listeners()

    async def async_set_temperature(self, **kwargs: Any) -> None:
        self._require_control()
        previous = self.target_temperature
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is not None:
            temperature = float(temperature)
            if self.is_boosting:
                # Le planning (ou toi) change la consigne pendant un boost : elle
                # devient la consigne de retour, le boost reste au-dessus.
                self._boost_base = round(temperature * 2) / 2
                await self._async_apply_target(self._boost_base + self.boost_delta)
            else:
                if self._zone_mode and round(temperature * 2) != round((previous or 0) * 2):
                    # Nouvelle consigne (créneau du planning) : la correction
                    # accumulée pour l'ancienne n'a plus de sens.
                    self._offset = 0.0
                await self._async_apply_target(temperature)
            self.async_write_ha_state()
        # Sans hvac_mode (planning) comme avec hvac_mode heat : le poêle doit
        # être en route si le thermostat est sur Chauffe. En Arrêt, rien.
        mode = kwargs.get(ATTR_HVAC_MODE)
        if mode == HVACMode.OFF:
            await self.async_set_hvac_mode(HVACMode.OFF)
        elif self.is_boosting:
            self._boost_prev_off = False  # le planning veut le poêle en route
        else:
            # Créneau du planning : rallume le poêle s'il a été éteint, sauf si
            # le thermostat est en Arrêt (planning ignoré).
            await self._async_ensure_running("planning")
            self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Interrupteur général, manœuvré depuis HA."""
        self._require_control()
        if self.is_boosting:
            self._boost_prev_off = False
            if hvac_mode == HVACMode.OFF:
                # Arrêt demandé pendant un boost : on arrête le boost et le poêle.
                self._boost_prev_enabled = False
                await self.async_stop_boost()
            else:
                self._boost_prev_enabled = True
                return
        if hvac_mode == HVACMode.OFF:
            self._enabled = False
            self._cancel_relight()
            self.async_write_ha_state()
            if self._stove_running:
                self.coordinator.last_shutdown = dt_util.utcnow()
                await self.coordinator.async_send_command(PARAM_POWER, POWER_OFF)
            return
        self._enabled = True
        self.async_write_ha_state()
        if (when := await self._async_ensure_running("thermostat")) is not None:
            self.async_write_ha_state()
            local = dt_util.as_local(when).strftime("%H:%M")
            raise HomeAssistantError(
                f"Rallumage du poêle bloqué jusqu'à {local} (délai minimal après "
                "une extinction) : il se fera automatiquement à cette heure"
            )

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        self._require_control()
        if preset_mode == PRESET_BOOST:
            await self.async_start_boost(BOOST_MINUTES)
            return
        self._ha_preset = preset_mode  # rétabli après une relance hors de HA (RM-73)
        if self.is_boosting:
            # Choisir Éco/Confort pendant un boost le termine, avec ce mode-là.
            self._boost_prev_eco = preset_mode == PRESET_ECO
            await self.async_stop_boost()
            return
        if preset_mode == self.preset_mode:
            self.async_write_ha_state()
            return
        await self.coordinator.async_send_command(
            PARAM_ECO, 1 if preset_mode == PRESET_ECO else 0
        )

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
