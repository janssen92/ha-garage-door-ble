"""Sensors: position and signal from the advertisement, operating data from the
drive, level of the open-door alarm."""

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
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DriveConfigEntry
from .bluetooth_path import BluetoothPath, Reach, async_bluetooth_path, async_track_adapters
from .coordinator import DriveCoordinator
from .entity import DriveAlarmEntity, DriveEntity, DriveOperatingEntity
from .open_alarm import Level
from .operating_data import EVENTS, OperatingData


@dataclass(frozen=True, kw_only=True)
class DriveSensorDescription(SensorEntityDescription):
    value_fn: Callable[[DriveCoordinator], float | int | None]


@dataclass(frozen=True, kw_only=True)
class OperatingSensorDescription(SensorEntityDescription):
    value_fn: Callable[[OperatingData], int | str | None]


SENSORS: tuple[DriveSensorDescription, ...] = (
    DriveSensorDescription(
        key="position",
        translation_key="position",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        value_fn=lambda coordinator: coordinator.position,
    ),
    DriveSensorDescription(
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

OPEN_LEVEL = SensorEntityDescription(
    key="open_level",
    translation_key="open_level",
    device_class=SensorDeviceClass.ENUM,
    options=[level.value for level in Level],
)

BLUETOOTH_PATH = SensorEntityDescription(
    key="bluetooth_path",
    translation_key="bluetooth_path",
    device_class=SensorDeviceClass.ENUM,
    options=[reach.value for reach in Reach],
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: DriveConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(DriveSensor(coordinator, description) for description in SENSORS)
    async_add_entities(
        [
            OpenLevelSensor(entry.runtime_data.open_alarm, coordinator.address, entry, OPEN_LEVEL),
            BluetoothPathSensor(coordinator, BLUETOOTH_PATH),
        ]
    )
    if (operating := entry.runtime_data.operating_data) is not None:
        async_add_entities(
            OperatingSensor(operating, coordinator.address, description) for description in OPERATING_SENSORS
        )


class DriveSensor(DriveEntity, SensorEntity):
    entity_description: DriveSensorDescription

    @property
    def native_value(self) -> float | int | None:
        return self.entity_description.value_fn(self.coordinator)


class OperatingSensor(DriveOperatingEntity, SensorEntity):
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


class OpenLevelSensor(DriveAlarmEntity, SensorEntity):
    @property
    def native_value(self) -> str | None:
        level = self._alarm.level
        return level.value if level is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Since when the door is in its phase, and whether that was acknowledged."""
        return {"since": self._alarm.since, "acknowledged": self._alarm.state.acknowledged}


class BluetoothPathSensor(DriveEntity, SensorEntity):
    """Available while the drive is not: that is when it is needed."""

    _path: BluetoothPath

    @property
    def available(self) -> bool:
        return True

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._path = async_bluetooth_path(self.hass, self.coordinator.address)
        self.async_on_remove(async_track_adapters(self._handle_coordinator_update))

    @callback
    def _handle_coordinator_update(self) -> None:
        path = async_bluetooth_path(self.hass, self.coordinator.address)
        if path != self._path:
            self._path = path
            self.async_write_ha_state()

    @property
    def native_value(self) -> str:
        return self._path.reach.value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"adapters": list(self._path.adapters), "heard_by": list(self._path.heard_by)}
