"""Binary sensors from the drive's advertisement.

Except for `moving` and `maintenance_required`, these come from the short
status packet, which some scanners see from a resting drive only rarely - they
can stay unknown for a long time after a restart and show the last value seen
afterwards.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import BinarySensorEntity, BinarySensorEntityDescription
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DriveConfigEntry
from .coordinator import DriveCoordinator
from .entity import DriveEntity


@dataclass(frozen=True, kw_only=True)
class DriveBinarySensorDescription(BinarySensorEntityDescription):
    value_fn: Callable[[DriveCoordinator], bool | None]


def _flag(name: str) -> Callable[[DriveCoordinator], bool | None]:
    return lambda coordinator: getattr(coordinator.info, name) if coordinator.info else None


BINARY_SENSORS: tuple[DriveBinarySensorDescription, ...] = (
    DriveBinarySensorDescription(
        key="moving",
        translation_key="moving",
        device_class=BinarySensorDeviceClass.MOVING,
        value_fn=lambda coordinator: coordinator.moving,
    ),
    DriveBinarySensorDescription(
        key="low_battery",
        device_class=BinarySensorDeviceClass.BATTERY,
        value_fn=_flag("low_battery"),
    ),
    DriveBinarySensorDescription(
        key="maintenance_required",
        translation_key="maintenance_required",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=_flag("maintenance_required"),
    ),
    DriveBinarySensorDescription(
        key="protection_active",
        translation_key="protection_active",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_flag("protection_active"),
    ),
    DriveBinarySensorDescription(
        key="vacation_mode",
        translation_key="vacation_mode",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_flag("vacation_mode"),
    ),
    DriveBinarySensorDescription(
        key="emergency_mode",
        translation_key="emergency_mode",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_flag("emergency_mode"),
    ),
    DriveBinarySensorDescription(
        key="warning_time",
        translation_key="warning_time",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=_flag("warning_time"),
    ),
    DriveBinarySensorDescription(
        key="admins_can_be_teached",
        translation_key="admins_can_be_teached",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_flag("admins_can_be_teached"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: DriveConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities(DriveBinarySensor(coordinator, description) for description in BINARY_SENSORS)


class DriveBinarySensor(DriveEntity, BinarySensorEntity):
    entity_description: DriveBinarySensorDescription

    @property
    def is_on(self) -> bool | None:
        return self.entity_description.value_fn(self.coordinator)
