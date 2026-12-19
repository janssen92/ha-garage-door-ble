"""Setting of the open-door alarm: hint while the door is ventilating."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DriveConfigEntry
from .entity import DriveAlarmEntity

VENTILATION_HINT = SwitchEntityDescription(
    key="ventilation_hint", translation_key="ventilation_hint", entity_category=EntityCategory.CONFIG
)


async def async_setup_entry(
    hass: HomeAssistant, entry: DriveConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data
    async_add_entities([VentilationHintSwitch(data.open_alarm, data.coordinator.address, entry, VENTILATION_HINT)])


class VentilationHintSwitch(DriveAlarmEntity, SwitchEntity):
    @property
    def is_on(self) -> bool:
        return self._alarm.settings.ventilation_hint

    async def async_turn_on(self, **kwargs: Any) -> None:
        self._alarm.async_set_settings(replace(self._alarm.settings, ventilation_hint=True))

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._alarm.async_set_settings(replace(self._alarm.settings, ventilation_hint=False))
