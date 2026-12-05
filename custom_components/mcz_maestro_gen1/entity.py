"""Entité de base."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_SERIAL, DOMAIN, MANUFACTURER
from .coordinator import MaestroCoordinator


class MaestroEntity(CoordinatorEntity[MaestroCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: MaestroCoordinator, key: str) -> None:
        super().__init__(coordinator)
        serial = coordinator.config_entry.data[CONF_SERIAL]
        self._attr_unique_id = f"{serial}_{key}"
        firmware = coordinator.data.firmware if coordinator.data else None
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, serial)},
            manufacturer=MANUFACTURER,
            model="Maestro (1re génération)",
            name="Poêle MCZ",
            sw_version=str(firmware) if firmware is not None else None,
        )
