"""Interrupteur « Pilotage par Home Assistant » (coupe-circuit).

Coupé : l'intégration n'envoie plus AUCUNE commande au poêle (ni planning,
ni régulation, ni boost, ni rallumage) ; elle continue seulement à lire et
afficher l'état. Le poêle reste tel quel et se pilote avec l'appli MCZ ou
le panneau. Rallumé : HA reprend la main tout de suite (consigne renvoyée,
poêle rallumé si le thermostat est sur Chauffe).
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_OFF
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .coordinator import MaestroConfigEntry, MaestroCoordinator
from .entity import MaestroEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MaestroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([ControlSwitch(entry.runtime_data)])


class ControlSwitch(MaestroEntity, SwitchEntity, RestoreEntity):
    _attr_translation_key = "ha_control"

    def __init__(self, coordinator: MaestroCoordinator) -> None:
        super().__init__(coordinator, "ha_control")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is not None and last.state == STATE_OFF:
            self._set(False)

    @property
    def is_on(self) -> bool:
        return self.coordinator.control_enabled

    @property
    def icon(self) -> str:
        return "mdi:home-automation" if self.is_on else "mdi:cellphone-cog"

    def _set(self, enabled: bool) -> bool:
        if self.coordinator.control_enabled == enabled:
            return False
        self.coordinator.control_enabled = enabled
        climate = self.coordinator.climate
        if not enabled and climate is not None:
            climate.async_control_disabled()
        else:
            self.coordinator.async_update_listeners()
        return True

    async def async_turn_on(self, **kwargs: Any) -> None:
        changed = self._set(True)
        self.async_write_ha_state()
        climate = self.coordinator.climate
        if changed and climate is not None:
            await climate.async_control_enabled()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._set(False)
        self.async_write_ha_state()
