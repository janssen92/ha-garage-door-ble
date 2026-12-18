"""The garage door as a cover - only for drives with a key.

Open and close use the direction channels, stop an impulse; which of them is
sent, and when, is decided by the door's state model (door.py, ADR 0003).
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.cover import (
    CoverDeviceClass,
    CoverEntity,
    CoverEntityDescription,
    CoverEntityFeature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import DriveConfigEntry
from .coordinator import Direction, DriveCoordinator
from .door import Command, Door
from .entity import DriveEntity

DESCRIPTION = CoverEntityDescription(key="door", name=None, device_class=CoverDeviceClass.GARAGE)


async def async_setup_entry(
    hass: HomeAssistant, entry: DriveConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data
    if data.door is None:
        return
    async_add_entities([DriveCover(data.coordinator, data.door)])


class DriveCover(DriveEntity, CoverEntity):
    _attr_supported_features = CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP

    def __init__(self, coordinator: DriveCoordinator, door: Door) -> None:
        super().__init__(coordinator, DESCRIPTION)
        self._door = door

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self._door.async_add_listener(self.async_write_ha_state))

    @property
    def current_cover_position(self) -> int | None:
        position = self.coordinator.position
        return None if position is None else round(position)

    @property
    def is_closed(self) -> bool | None:
        position = self.coordinator.position
        return None if position is None else position == 0

    @property
    def is_opening(self) -> bool:
        return self._door.direction is Direction.OPENING

    @property
    def is_closing(self) -> bool:
        return self._door.direction is Direction.CLOSING

    async def async_open_cover(self, **kwargs: Any) -> None:
        await self._door.async_command(Command.OPEN)

    async def async_close_cover(self, **kwargs: Any) -> None:
        await self._door.async_command(Command.CLOSE)

    async def async_stop_cover(self, **kwargs: Any) -> None:
        await self._door.async_command(Command.STOP)
