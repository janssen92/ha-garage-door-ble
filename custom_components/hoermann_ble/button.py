"""Channel buttons - only for drives with an imported key."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HoermannConfigEntry
from .const import CHANNEL_IMPULSE, CHANNEL_LIGHT, CHANNEL_PARTIAL, CHANNEL_VENTILATION
from .controller import DriveController
from .coordinator import HoermannCoordinator
from .entity import HoermannEntity


@dataclass(frozen=True, kw_only=True)
class HoermannButtonDescription(ButtonEntityDescription):
    channel: int


BUTTONS: tuple[HoermannButtonDescription, ...] = (
    HoermannButtonDescription(key="impulse", translation_key="impulse", channel=CHANNEL_IMPULSE),
    HoermannButtonDescription(key="partial", translation_key="partial", channel=CHANNEL_PARTIAL),
    # Verified, but not every drive model has a ventilation position.
    HoermannButtonDescription(
        key="ventilation",
        translation_key="ventilation",
        channel=CHANNEL_VENTILATION,
        entity_registry_enabled_default=False,
    ),
    # Not verified against real hardware - the name says so.
    HoermannButtonDescription(
        key="light",
        translation_key="light",
        channel=CHANNEL_LIGHT,
        entity_registry_enabled_default=False,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: HoermannConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data
    if data.controller is None:
        return
    controller = data.controller
    async_add_entities(HoermannButton(data.coordinator, controller, description) for description in BUTTONS)


class HoermannButton(HoermannEntity, ButtonEntity):
    entity_description: HoermannButtonDescription

    def __init__(
        self, coordinator: HoermannCoordinator, controller: DriveController, description: HoermannButtonDescription
    ) -> None:
        super().__init__(coordinator, description)
        self._controller = controller

    async def async_press(self) -> None:
        await self._controller.async_send_channel(self.entity_description.channel)
