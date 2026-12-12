"""Sensors: position and signal from the advertisement, operating data from the drive."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HoermannConfigEntry
from .coordinator import HoermannCoordinator
from .entity import HoermannEntity, HoermannOperatingEntity
from .operating_data import EVENTS, OperatingData


@dataclass(frozen=True, kw_only=True)
class HoermannSensorDescription(SensorEntityDescription):
    value_fn: Callable[[HoermannCoordinator], float | int | None]


@dataclass(frozen=True, kw_only=True)
class OperatingSensorDescription(SensorEntityDescription):
    value_fn: Callable[[OperatingData], int | str | None]


SENSORS: tuple[HoermannSensorDescription, ...] = (
    HoermannSensorDescription(
        key="position",
        translation_key="position",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda coordinator: coordinator.position,
    ),
    HoermannSensorDescription(
        key="rssi",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        # On by default: it decides where the Bluetooth proxy goes (user story 23).
        value_fn=lambda coordinator: coordinator.info.rssi if coordinator.info else None,
    ),
)

OPERATING_SENSORS: tuple[OperatingSensorDescription, ...] = (
    OperatingSensorDescription(
        key="operating_hours",
        translation_key="operating_hours",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.HOURS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.operating_hours,
    ),
    OperatingSensorDescription(
        key="cycles",
        translation_key="cycles",
        state_class=SensorStateClass.TOTAL_INCREASING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.cycles,
    ),
    OperatingSensorDescription(
        key="last_event",
        translation_key="last_event",
        device_class=SensorDeviceClass.ENUM,
        options=EVENTS,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.last_event.event if data.last_event else None,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: HoermannConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(HoermannSensor(coordinator, description) for description in SENSORS)
    if (operating := entry.runtime_data.operating_data) is not None:
        async_add_entities(
            OperatingSensor(operating, coordinator.address, description) for description in OPERATING_SENSORS
        )


class HoermannSensor(HoermannEntity, SensorEntity):
    entity_description: HoermannSensorDescription

    @property
    def native_value(self) -> float | int | None:
        return self.entity_description.value_fn(self.coordinator)


class OperatingSensor(HoermannOperatingEntity, SensorEntity):
    entity_description: OperatingSensorDescription

    @property
    def native_value(self) -> int | str | None:
        return None if self.coordinator.data is None else self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """The last event's time (by the drive's clock) and channel."""
        if self.entity_description.key != "last_event" or self.coordinator.data is None:
            return None
        if (event := self.coordinator.data.last_event) is None:
            return None
        return {"time": event.time.isoformat(), "channel": event.channel}
