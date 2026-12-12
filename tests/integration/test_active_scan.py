"""Asking the scanners for an active scan: the long packet (position) is a scan response."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.garage_door_ble.const import (
    ACTIVE_SCAN_DELAY,
    ACTIVE_SCAN_DURATION,
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    PERIODIC_SCAN_DURATION,
    RUN_SCAN_DURATION,
    RUN_SCAN_ROUNDS,
)

from .conftest import ADDRESS, OTHER_ADDRESS, inject, long_packet, short_packet, state_of

REFRESH = "button.garage_query_position"
PERIODIC_SCAN_INTERVAL = timedelta(minutes=DEFAULT_SCAN_INTERVAL)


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
    assert state_of(hass, REFRESH).state != "unavailable"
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


async def test_a_run_is_followed_by_an_active_scan(
    hass: HomeAssistant, entry_sensors_only: MockConfigEntry, active_scan: AsyncMock
) -> None:
    """Without it a passive scanner sees no position at all during and after a run."""
    await _setup(hass, entry_sensors_only)
    inject(hass, short_packet(position=0))
    await hass.async_block_till_done()
    active_scan.assert_not_awaited()

    async def run_ends(*_: object) -> None:
        inject(hass, short_packet(position=0))  # the run ends within the scan window

    active_scan.side_effect = run_ends
    inject(hass, short_packet(position=0, moving=True))
    await hass.async_block_till_done()
    assert [c.args[1] for c in active_scan.await_args_list] == [RUN_SCAN_DURATION, ACTIVE_SCAN_DURATION]


async def test_a_long_run_gets_more_rounds_but_not_endless(
    hass: HomeAssistant, entry_sensors_only: MockConfigEntry, active_scan: AsyncMock
) -> None:
    await _setup(hass, entry_sensors_only)
    inject(hass, short_packet(position=0, moving=True))
    await hass.async_block_till_done()
    assert [c.args[1] for c in active_scan.await_args_list] == [RUN_SCAN_DURATION] * RUN_SCAN_ROUNDS

    inject(hass, short_packet(position=0, moving=True))  # still the same run: no second follow-up
    await hass.async_block_till_done()
    assert active_scan.await_count == RUN_SCAN_ROUNDS


async def test_one_periodic_scan_for_all_drives(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, active_scan: AsyncMock
) -> None:
    other = MockConfigEntry(domain=DOMAIN, unique_id=OTHER_ADDRESS, title="Garage 2", data={})
    other.add_to_hass(hass)
    await _setup(hass, entry_with_key)  # sets up both
    assert other.state is ConfigEntryState.LOADED
    for address in (ADDRESS, OTHER_ADDRESS):  # positions known: no start-up scan
        inject(hass, short_packet(position=0), address)
        inject(hass, long_packet(position=0), address)
    await hass.async_block_till_done()

    async_fire_time_changed(hass, dt_util.utcnow() + PERIODIC_SCAN_INTERVAL + timedelta(seconds=1))
    await hass.async_block_till_done()
    active_scan.assert_awaited_once_with(hass, PERIODIC_SCAN_DURATION)

    assert await hass.config_entries.async_unload(entry_with_key.entry_id)
    async_fire_time_changed(hass, dt_util.utcnow() + 2 * PERIODIC_SCAN_INTERVAL + timedelta(seconds=2))
    await hass.async_block_till_done()
    assert active_scan.await_count == 2  # the other drive still wants it

    assert await hass.config_entries.async_unload(other.entry_id)
    async_fire_time_changed(hass, dt_util.utcnow() + 3 * PERIODIC_SCAN_INTERVAL + timedelta(seconds=3))
    await hass.async_block_till_done()
    assert active_scan.await_count == 2


async def _set_interval(hass: HomeAssistant, entry: MockConfigEntry, minutes: int) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "init"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_SCAN_INTERVAL: minutes})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options[CONF_SCAN_INTERVAL] == minutes


async def _scans_within(hass: HomeAssistant, minutes: float, active_scan: AsyncMock) -> int:
    active_scan.reset_mock()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=minutes, seconds=1))
    await hass.async_block_till_done()
    return active_scan.await_count


async def test_the_interval_is_an_option(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, active_scan: AsyncMock, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, entry_with_key)
    inject(hass, long_packet(position=0))
    await _set_interval(hass, entry_with_key, 15)
    inject(hass, long_packet(position=0))  # reloaded: position known again, no start-up scan
    await hass.async_block_till_done()
    assert await _scans_within(hass, DEFAULT_SCAN_INTERVAL, active_scan) == 0
    freezer.tick(timedelta(minutes=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    active_scan.assert_awaited_once_with(hass, PERIODIC_SCAN_DURATION)


async def test_interval_zero_turns_the_periodic_scan_off(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, active_scan: AsyncMock
) -> None:
    await _setup(hass, entry_with_key)
    await _set_interval(hass, entry_with_key, 0)
    inject(hass, long_packet(position=0))
    await hass.async_block_till_done()
    assert await _scans_within(hass, 60, active_scan) == 0


async def test_the_shortest_interval_of_all_doors_applies(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, active_scan: AsyncMock, freezer: FrozenDateTimeFactory
) -> None:
    other = MockConfigEntry(
        domain=DOMAIN, unique_id=OTHER_ADDRESS, title="Garage 2", data={}, options={CONF_SCAN_INTERVAL: 2}
    )
    other.add_to_hass(hass)
    await _setup(hass, entry_with_key)
    for address in (ADDRESS, OTHER_ADDRESS):
        inject(hass, short_packet(position=0), address)
        inject(hass, long_packet(position=0), address)
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=2, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    active_scan.assert_awaited_once_with(hass, PERIODIC_SCAN_DURATION)
