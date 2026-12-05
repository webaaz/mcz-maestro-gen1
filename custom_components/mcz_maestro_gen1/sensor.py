"""Capteurs du poêle."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    REVOLUTIONS_PER_MINUTE,
    EntityCategory,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .alarms import alarm_info
from .coordinator import MaestroConfigEntry
from .entity import MaestroEntity
from .protocol import FAN_AUTO, STATE_OPTIONS, MaestroInfo

_LOGGER = logging.getLogger(__name__)

FAN_OPTIONS = ["off", "1", "2", "3", "4", "5", "auto"]


def _fan(info: MaestroInfo) -> str | None:
    if info.fan == 0:
        return "off"
    if info.fan == FAN_AUTO:
        return "auto"
    return str(info.fan) if 1 <= info.fan <= 5 else None


@dataclass(frozen=True, kw_only=True)
class MaestroSensorDescription(SensorEntityDescription):
    value_fn: Callable[[MaestroInfo], float | int | str | None]


SENSORS: tuple[MaestroSensorDescription, ...] = (
    MaestroSensorDescription(
        key="stove_state",
        translation_key="stove_state",
        device_class=SensorDeviceClass.ENUM,
        options=STATE_OPTIONS,
        value_fn=lambda i: i.state,
    ),
    MaestroSensorDescription(
        key="ambient_temperature",
        translation_key="ambient_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda i: i.ambient_temperature,
    ),
    MaestroSensorDescription(
        key="target_temperature",
        translation_key="target_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda i: i.target_temperature,
    ),
    MaestroSensorDescription(
        key="fume_temperature",
        translation_key="fume_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        value_fn=lambda i: i.fume_temperature,
    ),
    MaestroSensorDescription(
        key="power_level",
        translation_key="power_level",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda i: i.power_level,
    ),
    MaestroSensorDescription(
        key="fan",
        translation_key="fan",
        device_class=SensorDeviceClass.ENUM,
        options=FAN_OPTIONS,
        value_fn=_fan,
    ),
    MaestroSensorDescription(
        key="operating_hours",
        translation_key="operating_hours",
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=0,
        value_fn=lambda i: i.operating_hours,
    ),
    MaestroSensorDescription(
        key="hours_to_service",
        translation_key="hours_to_service",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        value_fn=lambda i: i.hours_to_service,
    ),
    MaestroSensorDescription(
        key="ignitions",
        translation_key="ignitions",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda i: i.ignitions,
    ),
    MaestroSensorDescription(
        key="board_temperature",
        translation_key="board_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda i: i.board_temperature,
    ),
    MaestroSensorDescription(
        key="remote_probe_temperature",
        translation_key="remote_probe_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda i: i.remote_probe_temperature,
    ),
    MaestroSensorDescription(
        key="fume_fan_rpm",
        translation_key="fume_fan_rpm",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda i: i.fume_fan_rpm,
    ),
    MaestroSensorDescription(
        key="auger_rpm",
        translation_key="auger_rpm",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=REVOLUTIONS_PER_MINUTE,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda i: i.auger_rpm_live,
    ),
    MaestroSensorDescription(
        key="stove_clock",
        translation_key="stove_clock",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda i: i.stove_clock,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MaestroConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [MaestroSensor(coordinator, d) for d in SENSORS]
    entities.append(BoostUntilSensor(coordinator))
    entities.append(AlarmSensor(coordinator))
    async_add_entities(entities)


class MaestroSensor(MaestroEntity, SensorEntity):
    entity_description: MaestroSensorDescription

    def __init__(self, coordinator, description: MaestroSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> float | int | str | None:
        return self.entity_description.value_fn(self.coordinator.data)


class BoostUntilSensor(MaestroEntity, SensorEntity):
    """Heure de fin du boost en cours (inconnu s'il n'y en a pas)."""

    _attr_translation_key = "boost_until"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "boost_until")

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self):
        climate = self.coordinator.climate
        return climate.boost_until if climate is not None else None


class AlarmSensor(MaestroEntity, SensorEntity):
    """Alarme en cours, en clair, avec cause probable et action conseillée."""

    _attr_translation_key = "alarm_detail"
    _attr_icon = "mdi:alert-octagon"

    def __init__(self, coordinator) -> None:
        super().__init__(coordinator, "alarm_detail")
        self._logged_unknown: int | None = None

    @property
    def native_value(self) -> str:
        code = self.coordinator.data.state_code
        info = alarm_info(code)
        if info is None:
            return "Aucune"
        if info.code.startswith("état") and self._logged_unknown != code:
            self._logged_unknown = code
            _LOGGER.warning(
                "Alarme inconnue du poêle : état %s (trame %s) — à ajouter à la table",
                code,
                self.coordinator.data.raw,
            )
        return f"{info.code} – {info.label}" if not info.code.startswith("état") else info.label

    @property
    def extra_state_attributes(self) -> dict:
        code = self.coordinator.data.state_code
        info = alarm_info(code)
        if info is None:
            return {"state_code": code}
        return {
            "state_code": code,
            "code": info.code,
            "label": info.label,
            "cause": info.cause,
            "action": info.action,
            "remote_reset": info.remote_reset,
            "pellets": info.pellets,
        }
