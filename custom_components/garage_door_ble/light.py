"""The drive's light - only for drives with a key.

The drive reports nothing about its light and channel 2 toggles it, so the
state is assumed (ADR 0003): on while the door runs, off once the afterglow
time has passed, and whatever we switched last otherwise.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import LightEntity, LightEntityDescription
from homeassistant.components.light.const import ColorMode
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import DriveConfigEntry
from .coordinator import DriveCoordinator
from .door import Door
from .entity import DriveEntity

DESCRIPTION = LightEntityDescription(key="light", translation_key="light")


async def async_setup_entry(
    hass: HomeAssistant, entry: DriveConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data
    if data.door is None:
        return
    async_add_entities([DriveLight(data.coordinator, data.door)])


class DriveLight(DriveEntity, LightEntity, RestoreEntity):
    _attr_assumed_state = True
    _attr_color_mode = ColorMode.ONOFF

    def __init__(self, coordinator: DriveCoordinator, door: Door) -> None:
        super().__init__(coordinator, DESCRIPTION)
        self._attr_supported_color_modes = {ColorMode.ONOFF}
        self._door = door

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            self._door.async_restore_light(last.state == STATE_ON)
        self.async_on_remove(self._door.async_add_listener(self.async_write_ha_state))

    @property
    def is_on(self) -> bool | None:
        return self._door.light_on

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._door.async_set_light(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._door.async_set_light(False)
