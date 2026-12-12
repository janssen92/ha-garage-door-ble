"""Hoermann BlueSecur garage door drives mit der eigenen Lib (hoermann_lib)."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import CONF_QR_PREFIX, CONF_ROOT_ID, CONF_ROOT_KEY
from .controller import DriveController
from .coordinator import HoermannCoordinator
from .door import Door
from .hoermann_lib import Credentials

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.COVER, Platform.LIGHT, Platform.SENSOR]


@dataclass
class HoermannData:
    coordinator: HoermannCoordinator
    # None for a sensors-only entry (no key yet)
    door: Door | None


type HoermannConfigEntry = ConfigEntry[HoermannData]


def credentials_from_entry(entry: ConfigEntry) -> Credentials | None:
    if CONF_ROOT_KEY not in entry.data:
        return None
    assert entry.unique_id is not None
    return Credentials(
        device_address=entry.unique_id,
        root_id=entry.data[CONF_ROOT_ID],
        root_key=bytes.fromhex(entry.data[CONF_ROOT_KEY]),
        qr_prefix=entry.data.get(CONF_QR_PREFIX, ""),
    )


async def async_setup_entry(hass: HomeAssistant, entry: HoermannConfigEntry) -> bool:
    coordinator = HoermannCoordinator(hass, entry)
    credentials = credentials_from_entry(entry)
    door = Door(hass, coordinator, DriveController(hass, credentials, entry.title)) if credentials else None
    entry.runtime_data = HoermannData(coordinator=coordinator, door=door)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Start listening only once the entities exist, so none misses the first update.
    entry.async_on_unload(coordinator.async_start())
    if door is not None:
        entry.async_on_unload(door.async_start())
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HoermannConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
