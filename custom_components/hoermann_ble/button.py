"""Ventilation position (channel 3) - only for drives with a key."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HoermannConfigEntry
from .coordinator import HoermannCoordinator
from .door import Command, Door
from .entity import HoermannEntity

VENTILATION = ButtonEntityDescription(key="ventilation", translation_key="ventilation")


async def async_setup_entry(
    hass: HomeAssistant, entry: HoermannConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data
    if data.door is None:
        return
    async_add_entities([HoermannVentilationButton(data.coordinator, data.door)])


class HoermannVentilationButton(HoermannEntity, ButtonEntity):
    def __init__(self, coordinator: HoermannCoordinator, door: Door) -> None:
        super().__init__(coordinator, VENTILATION)
        self._door = door

    async def async_press(self) -> None:
        await self._door.async_command(Command.VENTILATE)
