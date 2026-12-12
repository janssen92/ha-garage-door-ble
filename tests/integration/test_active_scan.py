"""Asking the scanners for an active scan: the long packet (position) is a scan response."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.garage_door_ble.const import ACTIVE_SCAN_DELAY, ACTIVE_SCAN_DURATION

from .conftest import inject, long_packet, short_packet

REFRESH = "button.garage_query_position"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _after_delay(hass: HomeAssistant) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=ACTIVE_SCAN_DELAY + 1))
    await hass.async_block_till_done()


async def test_the_button_asks_for_an_active_scan(
    hass: HomeAssistant, entry_sensors_only: MockConfigEntry, active_scan: AsyncMock
) -> None:
    await _setup(hass, entry_sensors_only)
    # usable before the drive was seen at all - that is when it is needed most
    assert hass.states.get(REFRESH).state != "unavailable"
    await hass.services.async_call("button", "press", {"entity_id": REFRESH}, blocking=True)
    active_scan.assert_awaited_once_with(hass, ACTIVE_SCAN_DURATION)


async def test_without_a_position_a_scan_follows_the_setup(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, active_scan: AsyncMock
) -> None:
    await _setup(hass, entry_with_key)
    inject(hass, short_packet(position=0))  # status only: still no position
    await hass.async_block_till_done()
    active_scan.assert_not_awaited()  # the scanners get time to connect first
    await _after_delay(hass)
    active_scan.assert_awaited_once_with(hass, ACTIVE_SCAN_DURATION)


async def test_a_known_position_needs_no_scan(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, active_scan: AsyncMock
) -> None:
    await _setup(hass, entry_with_key)
    inject(hass, long_packet(position=40))
    await hass.async_block_till_done()
    await _after_delay(hass)
    active_scan.assert_not_awaited()


async def test_no_scan_after_unload(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, active_scan: AsyncMock
) -> None:
    await _setup(hass, entry_with_key)
    assert await hass.config_entries.async_unload(entry_with_key.entry_id)
    assert entry_with_key.state is ConfigEntryState.NOT_LOADED
    await _after_delay(hass)
    active_scan.assert_not_awaited()
