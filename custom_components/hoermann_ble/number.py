"""Settings of the open-door alarm: times in minutes, ventilation threshold."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberEntityDescription, NumberMode
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HoermannConfigEntry
from .entity import HoermannAlarmEntity


@dataclass(frozen=True, kw_only=True)
class AlarmNumberDescription(NumberEntityDescription):
    setting: str  # field of AlarmSettings
    scale: float = 1.0  # stored = shown * scale


def _minutes(key: str, minimum: float) -> AlarmNumberDescription:
    return AlarmNumberDescription(
        key=key,
        translation_key=key,
        setting=key,
        scale=60.0,
        device_class=NumberDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        native_min_value=minimum,
        native_max_value=240,
        native_step=1,
        mode=NumberMode.BOX,
        entity_category=EntityCategory.CONFIG,
    )


NUMBERS: tuple[AlarmNumberDescription, ...] = (
    _minutes("warning_after", 1),
    _minutes("alarm_after", 1),
    _minutes("repeat", 0),  # 0: no repetition
    AlarmNumberDescription(
        key="ventilation_max",
        translation_key="ventilation_max",
        setting="ventilation_max",
        native_unit_of_measurement=PERCENTAGE,
        native_min_value=0,
        native_max_value=50,
        native_step=1,
        mode=NumberMode.BOX,
        entity_category=EntityCategory.CONFIG,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: HoermannConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data
    async_add_entities(
        AlarmNumber(data.open_alarm, data.coordinator.address, entry, description) for description in NUMBERS
    )


class AlarmNumber(HoermannAlarmEntity, NumberEntity):
    entity_description: AlarmNumberDescription

    @property
    def native_value(self) -> float:
        description = self.entity_description
        value: float = getattr(self._alarm.settings, description.setting)
        return value / description.scale

    async def async_set_native_value(self, value: float) -> None:
        description = self.entity_description
        self._alarm.async_set_settings(**{description.setting: value * description.scale})
