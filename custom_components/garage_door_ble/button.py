"""Ventilation position (channel 3) - only for drives with a key -,
acknowledging the open-door alarm and asking for the position (for every drive)."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DriveConfigEntry
from .coordinator import DriveCoordinator
from .door import Command, Door
from .entity import DriveAlarmEntity, DriveEntity

VENTILATION = ButtonEntityDescription(key="ventilation", translation_key="ventilation")
ACKNOWLEDGE = ButtonEntityDescription(key="acknowledge_alarm", translation_key="acknowledge_alarm")
QUERY_POSITION = ButtonEntityDescription(
    key="query_position", translation_key="query_position", entity_category=EntityCategory.DIAGNOSTIC
)


async def async_setup_entry(
    hass: HomeAssistant, entry: DriveConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data
    async_add_entities(
        [
            AcknowledgeButton(data.open_alarm, data.coordinator.address, entry, ACKNOWLEDGE),
            QueryPositionButton(data.coordinator, QUERY_POSITION),
        ]
    )
    if data.door is not None:
        async_add_entities([DriveVentilationButton(data.coordinator, data.door)])


class DriveVentilationButton(DriveEntity, ButtonEntity):
    def __init__(self, coordinator: DriveCoordinator, door: Door) -> None:
        super().__init__(coordinator, VENTILATION)
        self._door = door

    async def async_press(self) -> None:
        await self._door.async_command(Command.VENTILATE)


class AcknowledgeButton(DriveAlarmEntity, ButtonEntity):
    async def async_press(self) -> None:
        self._alarm.async_acknowledge()


class QueryPositionButton(DriveEntity, ButtonEntity):
    """An active scan, so the drive sends its position (long packet)."""

    @property
    def available(self) -> bool:
        return True  # most useful while nothing has been heard from the drive

    async def async_press(self) -> None:
        await self.coordinator.async_request_long_packet()
