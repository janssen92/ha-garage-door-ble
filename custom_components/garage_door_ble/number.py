"""Settings of the open-door alarm: times in minutes, ventilation threshold."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DriveConfigEntry
from .entity import DriveAlarmEntity
from .open_alarm import AlarmSettings


@dataclass(frozen=True, kw_only=True)
class AlarmNumberDescription(NumberEntityDescription):
    shown: Callable[[AlarmSettings], float]
    changed: Callable[[AlarmSettings, float], AlarmSettings]


def _minutes(
    key: str,
    minimum: float,
    shown: Callable[[AlarmSettings], float],
    changed: Callable[[AlarmSettings, float], AlarmSettings],
) -> AlarmNumberDescription:
    return AlarmNumberDescription(
        key=key,
        translation_key=key,
        shown=shown,
        changed=changed,
        device_class=NumberDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        native_min_value=minimum,
        native_max_value=240,
        native_step=1,
        mode=NumberMode.BOX,
        entity_category=EntityCategory.CONFIG,
    )


def _shown_repeat(settings: AlarmSettings) -> float:
    return 0.0 if settings.repeat is None else settings.repeat / 60


def _changed_repeat(settings: AlarmSettings, minutes: float) -> AlarmSettings:
    """A number entity cannot be empty: 0 minutes is how the user turns repetition off."""
    return replace(settings, repeat=minutes * 60 if minutes > 0 else None)


NUMBERS: tuple[AlarmNumberDescription, ...] = (
    _minutes(
        "warning_after",
        1,
        shown=lambda settings: settings.warning_after / 60,
        changed=lambda settings, minutes: replace(settings, warning_after=minutes * 60),
    ),
    _minutes(
        "alarm_after",
        1,
        shown=lambda settings: settings.alarm_after / 60,
        changed=lambda settings, minutes: replace(settings, alarm_after=minutes * 60),
    ),
    _minutes("repeat", 0, shown=_shown_repeat, changed=_changed_repeat),
    AlarmNumberDescription(
        key="ventilation_max",
        translation_key="ventilation_max",
        shown=lambda settings: settings.ventilation_max,
        changed=lambda settings, percent: replace(settings, ventilation_max=percent),
        native_unit_of_measurement=PERCENTAGE,
        native_min_value=0,
        native_max_value=50,
        native_step=1,
        mode=NumberMode.BOX,
        entity_category=EntityCategory.CONFIG,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: DriveConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data
    async_add_entities(
        AlarmNumber(data.open_alarm, data.coordinator.address, entry, description) for description in NUMBERS
    )


class AlarmNumber(DriveAlarmEntity, NumberEntity):
    entity_description: AlarmNumberDescription

    @property
    def native_value(self) -> float:
        return self.entity_description.shown(self._alarm.settings)

    async def async_set_native_value(self, value: float) -> None:
        self._alarm.async_set_settings(self.entity_description.changed(self._alarm.settings, value))
