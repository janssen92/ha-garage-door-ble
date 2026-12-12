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
from .open_alarm import OpenAlarm, async_remove_stored
from .operating_data import OperatingDataCoordinator
from .pairing_watch import async_forget_pairing_window, async_watch_pairing_window

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.COVER,
    Platform.EVENT,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]


@dataclass
class HoermannData:
    coordinator: HoermannCoordinator
    open_alarm: OpenAlarm
    # None for a sensors-only entry (no key yet)
    door: Door | None
    operating_data: OperatingDataCoordinator | None = None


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
    controller = DriveController(hass, credentials, entry.title) if credentials else None
    door = Door(hass, coordinator, controller) if controller else None
    operating_data = OperatingDataCoordinator(hass, entry, coordinator, controller) if controller else None
    open_alarm = OpenAlarm(hass, entry, coordinator)
    await open_alarm.async_load()
    entry.runtime_data = HoermannData(
        coordinator=coordinator, open_alarm=open_alarm, door=door, operating_data=operating_data
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Start listening only once the entities exist, so none misses the first update.
    entry.async_on_unload(coordinator.async_start())
    entry.async_on_unload(open_alarm.async_start())
    if door is not None:
        entry.async_on_unload(door.async_start())
    if operating_data is not None:
        entry.async_on_unload(operating_data.async_start())
        entry.async_on_unload(async_watch_pairing_window(hass, entry, coordinator))
    else:
        async_forget_pairing_window(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HoermannConfigEntry) -> bool:
    if entry.disabled_by is not None:  # a reload keeps the warning, disabling ends it
        async_forget_pairing_window(hass, entry)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: HoermannConfigEntry) -> None:
    async_forget_pairing_window(hass, entry)
    await async_remove_stored(hass, entry)
