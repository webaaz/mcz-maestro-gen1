"""Thermostat du poêle.

Deux façons de mesurer :
- sans thermomètre de zone configuré : la consigne est transmise telle quelle
  au poêle, qui régule sur sa propre sonde ;
- avec des thermomètres de zone (options de l'intégration) : la température
  affichée est leur moyenne, la consigne est la température voulue dans la
  zone, et l'intégration corrige lentement la consigne du poêle
  (voir regulation.py).

Presets :
- Éco : Eco stop du poêle (il s'arrête/rallume seul autour de la consigne) ;
- Confort : le poêle tourne en continu ; sa puissance (1 à 4) est pilotée
  d'après la zone, un cran au plus par quart d'heure ; coupure de sécurité
  (Eco stop temporaire) si la zone dépasse nettement la consigne ;
- Boost : consigne relevée et puissance 4 pour une durée limitée, puis
  retour automatique au mode, à la puissance et à la consigne d'avant (ou à ceux que le planning a fixés entre
  temps).

Marche/arrêt : le thermostat est l'interrupteur général.
- Thermostat en Arrêt (choix fait dans HA) : poêle éteint, et le planning ne
  le rallume pas (il peut toujours changer la consigne).
- Thermostat en Chauffe : à chaque début de créneau du planning (consigne
  envoyée avec hvac_mode « heat »), si le poêle est éteint, y compris depuis
  le panneau ou l'appli, il est rallumé. Le délai minimal après une
  extinction est respecté (rallumage différé), et une extinction en cours
  n'est jamais interrompue. La veille de l'Eco stop n'est pas un arrêt : le
  poêle s'y rallume seul, HA ne force rien.
- Poêle allumé depuis le panneau ou l'appli alors que le thermostat est en
  Arrêt : le thermostat repasse en Chauffe.
- Alarme : le thermostat passe en Arrêt (planning suspendu, boost annulé),
  pour qu'aucun créneau ne rallume un poêle à vérifier (brasero plein de
  granulés après un échec d'allumage…). On le remet en Chauffe à la main.
La régulation de zone n'allume ni n'éteint jamais le poêle.
"""

from __future__ import annotations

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
    BOOST_POWER,
    CONF_BOOST_DELTA,
    CONF_OVERHEAT_DELAY,
    CONF_OVERHEAT_MARGIN,
    CONF_TEMPERATURE_SENSORS,
    DEFAULT_BOOST_DELTA,
    DEFAULT_OVERHEAT_DELAY,
    DEFAULT_OVERHEAT_MARGIN,
    DOMAIN,
    MORNING_COLD_GAP,
    MORNING_POWER,
    MORNING_POWER_COLD,
    MORNING_POWER_HOLD,
    MORNING_RAISE_MIN,
    OVERHEAT_MAX_POWER,
)
from .coordinator import MaestroConfigEntry, MaestroCoordinator
from .entity import MaestroEntity
from .protocol import (
    PARAM_ECO,
    PARAM_POWER,
    PARAM_POWER_LEVEL,
    PARAM_SETPOINT,
    POWER_OFF,
    POWER_ON,
    SETPOINT_MAX,
    SETPOINT_MIN,
    setpoint_value,
)
from .regulation import (
    REGULATION_INTERVAL,
    next_offset,
    next_power,
    stove_setpoint,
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
ATTR_OVERHEAT_CUT = "overheat_cut"
ATTR_BOOST_UNTIL = "boost_until"
ATTR_BOOST_BASE = "boost_base_target"
ATTR_BOOST_PREV_ECO = "boost_previous_eco"
ATTR_BOOST_PREV_OFF = "boost_previous_off"
ATTR_BOOST_PREV_ENABLED = "boost_previous_thermostat_on"
ATTR_BOOST_PREV_POWER = "boost_previous_power"
ATTR_RELIGHT_AT = "relight_scheduled_at"

# Nouvel essai de rallumage quand le poêle est encore en extinction.
RELIGHT_RETRY = timedelta(minutes=15)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MaestroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    opts = entry.options
    climate = MaestroClimate(entry.runtime_data, list(opts.get(CONF_TEMPERATURE_SENSORS, [])))
    climate.overheat_margin = float(opts.get(CONF_OVERHEAT_MARGIN, DEFAULT_OVERHEAT_MARGIN))
    climate.overheat_delay = timedelta(
        minutes=opts.get(CONF_OVERHEAT_DELAY, DEFAULT_OVERHEAT_DELAY)
    )
    climate.boost_delta = float(opts.get(CONF_BOOST_DELTA, DEFAULT_BOOST_DELTA))
    async_add_entities([climate])


class MaestroClimate(MaestroEntity, ClimateEntity, RestoreEntity):
    _attr_name = None  # entité principale : prend le nom de l'appareil
    _attr_translation_key = "poele"  # icônes des presets : icons.json
    _attr_hvac_modes = [HVACMode.HEAT, HVACMode.OFF]
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature_step = 0.5
    _attr_min_temp = SETPOINT_MIN
    _attr_max_temp = SETPOINT_MAX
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
        self._zone_target: float | None = None
        self._offset = 0.0
        # Coupure de sécurité en Confort (voir _async_check_overheat).
        self.overheat_margin = DEFAULT_OVERHEAT_MARGIN
        self.overheat_delay = timedelta(minutes=DEFAULT_OVERHEAT_DELAY)
        self._overheat_since: datetime | None = None
        self._overheat_cut = False
        # Boost (voir async_start_boost).
        self.boost_delta = DEFAULT_BOOST_DELTA
        self.boost_until: datetime | None = None
        self._boost_base: float | None = None
        self._boost_prev_eco = False
        self._boost_prev_off = False
        self._boost_prev_enabled = True
        self._boost_prev_power: int | None = None
        self._boost_unsub: CALLBACK_TYPE | None = None
        # Interrupteur général (voir la docstring du module).
        self._enabled: bool | None = None
        self._last_running: bool | None = None
        self._last_alarm: bool | None = None
        self._relight_at: datetime | None = None
        self._relight_unsub: CALLBACK_TYPE | None = None
        # Démarrage du matin : la régulation de puissance attend jusque-là.
        self._power_hold_until: datetime | None = None

    # --- Mise en route -------------------------------------------------------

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
        if last is not None:
            self._restore_boost(last.attributes)
        self.async_on_remove(self._cancel_boost_timer)
        self.async_on_remove(self._cancel_relight)
        if not self._zone_mode:
            return
        if last is not None:
            if (t := last.attributes.get(ATTR_TEMPERATURE)) is not None:
                self._zone_target = float(t)
            self._offset = float(last.attributes.get(ATTR_OFFSET, 0.0))
            self._overheat_cut = bool(last.attributes.get(ATTR_OVERHEAT_CUT, False))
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
        prev_power = attrs.get(ATTR_BOOST_PREV_POWER)
        self._boost_prev_power = int(prev_power) if prev_power is not None else None
        # Boost encore en cours : on replanifie la fin ; sinon on le termine.
        self._boost_unsub = async_track_point_in_utc_time(
            self.hass,
            self._async_boost_timer_fired,
            max(self.boost_until, dt_util.utcnow()),
        )

    @callback
    def _cancel_boost_timer(self) -> None:
        if self._boost_unsub is not None:
            self._boost_unsub()
            self._boost_unsub = None

    @callback
    def _async_zone_changed(self, event: Event[EventStateChangedData]) -> None:
        self.async_write_ha_state()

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
        if running and self._last_running is False and self._enabled is False:
            self._enabled = True
            self._log(
                "Poêle allumé depuis le panneau ou l'appli : thermostat repassé en Chauffe"
            )
        self._last_running = running
        super()._handle_coordinator_update()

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
        if not self._enabled or self.is_boosting:
            return None
        await self.coordinator.async_refresh()  # ne pas décider sur un état vieux de 30 min
        info = self.coordinator.data
        now = dt_util.utcnow()
        if info.state_code in (40, 41):  # extinction en cours : jamais interrompue
            when = self.coordinator.restart_allowed_at() or now + RELIGHT_RETRY
        elif not info.is_off:
            return None  # déjà en route (ou en alarme : on n'y touche pas)
        elif (when := self.coordinator.restart_allowed_at()) is None:
            self._log(f"Poêle éteint : rallumage ({reason})")
            await self.coordinator.async_send_command(PARAM_POWER, POWER_ON)
            return None
        local = dt_util.as_local(when).strftime("%H:%M")
        self._log(f"Poêle éteint : rallumage programmé à {local} ({reason})")
        self._schedule_relight(when)
        return when

    # --- Régulation de zone --------------------------------------------------

    async def _async_regulate(self, _now: datetime | None = None) -> None:
        """Un pas de régulation (appelé toutes les 15 min).

        Uniquement en combustion établie (puissance 1 à 5), et pas en Eco stop :
        pendant l'allumage, la veille ou l'extinction, la zone ne reflète pas
        la consigne et corriger ferait dériver la correction.
        """
        if self._zone_target is None:
            return
        if not self.is_boosting:
            await self._async_check_overheat()
        info = self.coordinator.data  # relu : la coupure a pu envoyer une commande
        if not info.is_burning or self._overheat_cut:
            return
        if info.eco_mode:
            # Eco stop : le poêle s'arrête/rallume seul autour de la consigne ;
            # corriger se battrait avec son hystérésis. Correction gelée.
            return
        zone = self._zone_temperature()
        if zone is None:
            return  # aucun thermomètre disponible : on ne touche à rien
        self._offset = next_offset(self._offset, self._zone_target, zone)
        await self._async_apply_stove_setpoint()
        if not self.is_boosting:
            await self._async_regulate_power(zone)
        self.async_write_ha_state()

    async def _async_regulate_power(self, zone: float) -> None:
        """Confort : la puissance suit ce qu'il manque dans la zone (un cran à la fois)."""
        assert self._zone_target is not None
        info = self.coordinator.data
        if not info.is_burning or info.eco_mode:
            return
        if self._power_hold_until is not None:
            if dt_util.utcnow() < self._power_hold_until:
                return  # démarrage du matin : on laisse chauffer
            self._power_hold_until = None
        power = next_power(info.power_level, self._zone_target, zone)
        if power != info.power_level:
            _LOGGER.debug("Puissance %s -> %s (zone %.1f °C)", info.power_level, power, zone)
            await self.coordinator.async_send_command(PARAM_POWER_LEVEL, power)

    async def _async_check_overheat(self) -> None:
        """Coupure de sécurité en mode Confort.

        Si la zone dépasse la consigne de plus de `overheat_margin` pendant au
        moins `overheat_delay` alors que le poêle est déjà au ralenti
        (puissance ≤ 2), on active temporairement l'Eco stop : le poêle
        s'éteint lui-même puis se rallumera quand la température redescendra.
        Une fois la zone revenue sous la consigne et le poêle rallumé, on
        repasse en Confort.
        """
        info = self.coordinator.data
        zone = self._zone_temperature()
        assert self._zone_target is not None
        if self._overheat_cut:
            if zone is not None and zone < self._zone_target and info.is_burning:
                self._overheat_cut = False
                self._log(
                    f"Zone revenue à {zone:.1f} °C : retour en Confort (Eco stop désactivé)"
                )
                if info.eco_mode:
                    await self.coordinator.async_send_command(PARAM_ECO, 0)
            return
        if (
            not self.overheat_margin
            or info.eco_mode
            or not info.is_burning
            or info.power_level > OVERHEAT_MAX_POWER
            or zone is None
            or zone <= self._zone_target + self.overheat_margin
        ):
            self._overheat_since = None
            return
        now = dt_util.utcnow()
        if self._overheat_since is None:
            self._overheat_since = now
        if now - self._overheat_since < self.overheat_delay:
            return
        self._overheat_cut = True
        self._overheat_since = None
        self._log(
            f"Zone à {zone:.1f} °C pour une consigne de {self._zone_target:.1f} °C : "
            "coupure de sécurité (Eco stop activé temporairement)"
        )
        await self.coordinator.async_send_command(PARAM_ECO, 1)
        self.async_write_ha_state()

    async def _async_apply_stove_setpoint(self) -> None:
        assert self._zone_target is not None
        wanted = stove_setpoint(self._zone_target, self._offset)
        if round(wanted * 2) == round(self.coordinator.data.target_temperature * 2):
            return
        await self.coordinator.async_send_command(PARAM_SETPOINT, setpoint_value(wanted))

    async def _async_apply_target(self, temperature: float) -> None:
        """Applique une consigne (zone ou poêle selon le mode de mesure)."""
        temperature = min(SETPOINT_MAX, max(SETPOINT_MIN, round(temperature * 2) / 2))
        if self._zone_mode:
            self._zone_target = temperature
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

        Consigne + boost_delta, puissance 4 (au moins), Eco stop coupé, correction
        avancée, et
        allumage si le poêle est éteint (demande explicite : passe outre le
        délai anti-rallumage, avec un avertissement). Une extinction en cours
        n'est jamais interrompue.
        """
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
            self._boost_prev_eco = info.eco_mode and not self._overheat_cut
            self._boost_prev_off = not self._stove_running
            self._boost_prev_enabled = bool(self._enabled)
            self._boost_prev_power = info.power_level
        self._enabled = True
        self._cancel_relight()
        self._overheat_cut = False
        self._overheat_since = None
        self._cancel_boost_timer()
        self.boost_until = dt_util.utcnow() + timedelta(minutes=minutes)
        self._boost_unsub = async_track_point_in_utc_time(
            self.hass, self._async_boost_timer_fired, self.boost_until
        )
        local_end = dt_util.as_local(self.boost_until).strftime("%H:%M")
        self._log(f"Boost jusqu'à {local_end}")
        self._notify_listeners()

        assert self._boost_base is not None
        if self._zone_mode:
            self._offset = max(self._offset, BOOST_MIN_OFFSET)
        await self._async_apply_target(self._boost_base + self.boost_delta)
        if self.coordinator.data.eco_mode:
            await self.coordinator.async_send_command(PARAM_ECO, 0)
        if self.coordinator.data.power_level < BOOST_POWER:
            await self.coordinator.async_send_command(PARAM_POWER_LEVEL, BOOST_POWER)
        if self.coordinator.data.is_off:
            if self.coordinator.restart_allowed_at() is not None:
                self._log(
                    "Attention : rallumage forcé par le boost peu après une extinction"
                )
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
        prev_power, self._boost_prev_power = self._boost_prev_power, None
        if (
            prev_power is not None
            and 1 <= prev_power <= 5
            and prev_power != self.coordinator.data.power_level
        ):
            await self.coordinator.async_send_command(PARAM_POWER_LEVEL, prev_power)
        self._enabled = self._boost_prev_enabled
        if self._boost_prev_off and self._stove_running:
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
        if self._overheat_cut:
            return PRESET_COMFORT  # Eco stop temporaire : le choix reste Confort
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
            ATTR_STOVE_SETPOINT: info.target_temperature,
            ATTR_STOVE_PROBE: info.ambient_temperature,
        }
        if (allowed := self.coordinator.restart_allowed_at()) is not None:
            attrs["restart_blocked_until"] = allowed.isoformat()
        if self.boost_until is not None:
            attrs[ATTR_BOOST_UNTIL] = self.boost_until.isoformat()
            attrs[ATTR_BOOST_BASE] = self._boost_base
            attrs[ATTR_BOOST_PREV_ECO] = self._boost_prev_eco
            attrs[ATTR_BOOST_PREV_OFF] = self._boost_prev_off
            attrs[ATTR_BOOST_PREV_ENABLED] = self._boost_prev_enabled
            attrs[ATTR_BOOST_PREV_POWER] = self._boost_prev_power
        if self._relight_at is not None:
            attrs[ATTR_RELIGHT_AT] = self._relight_at.isoformat()
        if self._zone_mode:
            attrs[ATTR_OFFSET] = self._offset
            attrs[ATTR_OVERHEAT_CUT] = self._overheat_cut
            attrs[ATTR_ZONE_SENSORS] = self._zone_sensors
        return attrs

    # --- Commandes -----------------------------------------------------------

    async def _async_morning_power(self, target: float) -> None:
        """Démarrage du matin : puissance 3, ou 4 si la zone est très froide.

        En Éco, le poêle garde cette puissance (aussi à ses relances de la
        journée) ; en Confort, la régulation reprend la main après 30 min.
        """
        zone = (
            self._zone_temperature()
            if self._zone_mode
            else self.coordinator.data.ambient_temperature
        )
        cold = zone is not None and target - zone > MORNING_COLD_GAP
        power = MORNING_POWER_COLD if cold else MORNING_POWER
        self._power_hold_until = dt_util.utcnow() + timedelta(minutes=MORNING_POWER_HOLD)
        zone_txt = f"zone à {zone:.1f} °C" if zone is not None else "zone inconnue"
        self._log(f"Démarrage du matin : puissance {power} ({zone_txt}, consigne {target:.1f} °C)")
        if self.coordinator.data.power_level != power:
            await self.coordinator.async_send_command(PARAM_POWER_LEVEL, power)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        previous = self.target_temperature
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is not None:
            temperature = float(temperature)
            if self.is_boosting:
                # Le planning (ou toi) change la consigne pendant un boost : elle
                # devient la consigne de retour, le boost reste au-dessus.
                self._boost_base = round(temperature * 2) / 2
                await self._async_apply_target(self._boost_base + self.boost_delta)
            else:
                await self._async_apply_target(temperature)
            self.async_write_ha_state()
        if (mode := kwargs.get(ATTR_HVAC_MODE)) is None:
            return
        if mode == HVACMode.OFF:
            await self.async_set_hvac_mode(HVACMode.OFF)
        elif self.is_boosting:
            self._boost_prev_off = False  # le planning veut le poêle en route
        else:
            # Créneau du planning : rallume le poêle s'il a été éteint, sauf si
            # le thermostat est en Arrêt (planning ignoré).
            await self._async_ensure_running("planning")
            if (
                self._enabled
                and temperature is not None
                and previous is not None
                and float(temperature) - previous >= MORNING_RAISE_MIN
            ):
                # Créneau qui remonte nettement la consigne : c'est le matin.
                await self._async_morning_power(float(temperature))
            self.async_write_ha_state()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Interrupteur général, manœuvré depuis HA."""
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
        if preset_mode == PRESET_BOOST:
            await self.async_start_boost(BOOST_MINUTES)
            return
        self._overheat_cut = False  # choix explicite : on oublie la coupure auto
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
