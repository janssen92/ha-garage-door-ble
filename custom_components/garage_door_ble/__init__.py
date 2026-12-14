"""Garage Door BLE: garage door drives with BlueSecur Bluetooth, via the own lib (drive_lib)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.typing import ConfigType

from .blueprint import async_install_blueprint, async_register_blueprint_command
from .card import async_register_card
from .cleanup import async_remove_leftovers
from .const import (
    ACTIVE_SCAN_DELAY,
    CONF_QR_PREFIX,
    CONF_ROOT_ID,
    CONF_ROOT_KEY,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from .controller import DriveController
from .coordinator import DriveCoordinator
from .door import Door
from .drive_lib import Credentials
from .open_alarm import OpenAlarm, async_remove_stored
from .operating_data import OperatingDataCoordinator
from .scan import periodic_scan

_LOGGER = logging.getLogger(__name__)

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
class DriveData:
    coordinator: DriveCoordinator
    open_alarm: OpenAlarm
    # None for a sensors-only entry (no key yet)
    door: Door | None
    operating_data: OperatingDataCoordinator | None = None


type DriveConfigEntry = ConfigEntry[DriveData]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    await async_register_card(hass)
    async_register_blueprint_command(hass)
    try:
        await async_install_blueprint(hass)
    except (OSError, HomeAssistantError) as exc:  # only the notifications need it, not the doors
        _LOGGER.warning("Could not install the notification blueprint: %s", exc)
    return True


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


async def async_setup_entry(hass: HomeAssistant, entry: DriveConfigEntry) -> bool:
    async_remove_leftovers(hass, entry)
    coordinator = DriveCoordinator(hass, entry)
    credentials = credentials_from_entry(entry)
    controller = DriveController(hass, credentials, entry.title) if credentials else None
    door = Door(hass, coordinator, controller) if controller else None
    operating_data = OperatingDataCoordinator(hass, entry, coordinator, controller) if controller else None
    open_alarm = OpenAlarm(hass, entry, coordinator)
    await open_alarm.async_load()
    entry.runtime_data = DriveData(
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

    @callback
    def _ask_for_position(_now: datetime) -> None:
        if coordinator.position is None:
            entry.async_create_background_task(hass, coordinator.async_request_long_packet(), "active scan")

    entry.async_on_unload(async_call_later(hass, ACTIVE_SCAN_DELAY, _ask_for_position))
    interval = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
    entry.async_on_unload(periodic_scan(hass).async_add_drive(interval))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: DriveConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: DriveConfigEntry) -> None:
    await async_remove_stored(hass, entry)
