"""Capteurs binaires du poêle."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import REMOTE_PROBE_STALE_AFTER
from .coordinator import MaestroConfigEntry
from .entity import MaestroEntity
from .protocol import MaestroInfo


@dataclass(frozen=True, kw_only=True)
class MaestroBinaryDescription(BinarySensorEntityDescription):
    value_fn: Callable[[MaestroInfo], bool]


BINARY_SENSORS: tuple[MaestroBinaryDescription, ...] = (
    MaestroBinaryDescription(
        key="heating",
        translation_key="heating",
        device_class=BinarySensorDeviceClass.HEAT,
        value_fn=lambda i: i.is_heating,
    ),
    MaestroBinaryDescription(
        key="alarm",
        translation_key="alarm",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda i: i.has_alarm,
    ),
    MaestroBinaryDescription(
        key="eco_mode", translation_key="eco_mode", value_fn=lambda i: i.eco_mode
    ),
    MaestroBinaryDescription(
        key="silent_mode", translation_key="silent_mode", value_fn=lambda i: i.silent_mode
    ),
    MaestroBinaryDescription(
        key="chrono", translation_key="chrono", value_fn=lambda i: i.chrono
    ),
    MaestroBinaryDescription(
        key="dynamic_mode", translation_key="dynamic_mode", value_fn=lambda i: i.dynamic_mode
    ),
    MaestroBinaryDescription(
        key="summer_mode", translation_key="summer_mode", value_fn=lambda i: i.summer_mode
    ),
    MaestroBinaryDescription(
        key="igniter",
        translation_key="igniter",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda i: i.igniter_on,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MaestroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        MaestroBinarySensor(coordinator, d) for d in BINARY_SENSORS
    ]
    entities.append(MaestroConnectivity(coordinator))
    entities.append(RemoteProbeProblem(coordinator))
    async_add_entities(entities)


class MaestroBinarySensor(MaestroEntity, BinarySensorEntity):
    entity_description: MaestroBinaryDescription

    def __init__(self, coordinator, description: MaestroBinaryDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        return self.entity_description.value_fn(self.coordinator.data)


class MaestroConnectivity(MaestroEntity, BinarySensorEntity):
    """Connexion au poêle : reste disponible pour signaler la panne."""

    _attr_translation_key = "connectivity"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "connectivity")

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self.coordinator.last_update_success


class RemoteProbeProblem(MaestroEntity, BinarySensorEntity):
    """Alerte si la sonde de la télécommande disparaît, ou ne varie plus
    pendant 6 h poêle allumé (piles ?).

    Le poêle régule peut-être sur cette sonde : si elle tombe, son
    comportement peut changer. La correction de zone compense, mais il vaut
    mieux le savoir.
    """

    _attr_translation_key = "remote_probe_problem"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "remote_probe_problem")

    @property
    def is_on(self) -> bool:
        if self.coordinator.data.remote_probe_temperature is None:
            return True
        changed = self.coordinator.remote_probe_changed_at
        return (
            self.coordinator.data.is_heating
            and changed is not None
            and dt_util.utcnow() - changed
            > timedelta(
                hours=REMOTE_PROBE_STALE_AFTER
            )
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        changed = self.coordinator.remote_probe_changed_at
        return {
            "reason": (
                "absente"
                if self.coordinator.data.remote_probe_temperature is None
                else "figée"
                if self.is_on
                else None
            ),
            "last_change": changed.isoformat() if changed else None,
        }
