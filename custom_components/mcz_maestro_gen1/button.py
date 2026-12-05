"""Bouton Boost : démarre un boost, ou l'arrête s'il est en cours."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .alarms import alarm_info
from .const import BOOST_MINUTES
from .protocol import PARAM_RESET_ALARM, RESET_ALARM_VALUE
from .coordinator import MaestroConfigEntry, MaestroCoordinator
from .entity import MaestroEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MaestroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([BoostButton(entry.runtime_data), AlarmResetButton(entry.runtime_data)])


class BoostButton(MaestroEntity, ButtonEntity):
    _attr_translation_key = "boost"

    def __init__(self, coordinator: MaestroCoordinator) -> None:
        super().__init__(coordinator, "boost")

    @property
    def icon(self) -> str:
        climate = self.coordinator.climate
        return "mdi:fire-off" if climate is not None and climate.is_boosting else "mdi:fire"

    async def async_press(self) -> None:
        climate = self.coordinator.climate
        if climate is None:
            raise HomeAssistantError("Thermostat du poêle indisponible")
        await climate.async_toggle_boost(BOOST_MINUTES)


class AlarmResetButton(MaestroEntity, ButtonEntity):
    """Acquitter l'alarme, seulement pour A01/A02 (manque de granulés).

    Désactivé par défaut tant que la commande n'a pas été validée en réel.
    Les alarmes de sécurité ne s'acquittent jamais à distance.
    """

    _attr_translation_key = "reset_alarm"
    _attr_icon = "mdi:alarm-light-off"
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: MaestroCoordinator) -> None:
        super().__init__(coordinator, "reset_alarm")

    async def async_press(self) -> None:
        info = alarm_info(self.coordinator.data.state_code)
        if info is None:
            raise HomeAssistantError("Aucune alarme en cours")
        if not info.remote_reset:
            raise HomeAssistantError(
                f"Alarme {info.code} ({info.label}) : acquittement à distance interdit "
                "(sécurité). À faire sur le poêle, après vérification."
            )
        await self.coordinator.async_send_command(PARAM_RESET_ALARM, RESET_ALARM_VALUE)
