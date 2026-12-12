"""Operating data (hours, cycles, last event), commands first, pairing-window warning."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from sim_drive import SimDrive

from custom_components.garage_door_ble.const import (
    DOMAIN,
    OPERATING_DATA_AFTER_RUN,
    OPERATING_DATA_INTERVAL,
    OPERATING_DATA_RETRY,
)
from custom_components.garage_door_ble.controller import DriveBusy, DriveController
from custom_components.garage_door_ble.drive_lib import DriveClient, NoAcknowledgement
from custom_components.garage_door_ble.operating_data import (
    SERVICE_CYCLES,
    SERVICE_OPERATING_HOURS,
    LastEvent,
    OperatingData,
    operating_data,
)
from custom_components.garage_door_ble.pairing_watch import issue_id

from .conftest import ADDRESS, inject, long_packet, short_packet

HOURS = "sensor.garage_operating_hours"
CYCLES = "sensor.garage_door_cycles"
EVENT = "sensor.garage_last_event"
PROPERTIES = "custom_components.garage_door_ble.controller.DriveController.async_read_properties"
READ = "custom_components.garage_door_ble.controller.DriveController.async_read_operating_data"

IMPULSE = (9, 100, bytes([7, 0, 4]))  # IMPULS_WITH_CLOCK by admin 7 on channel 4
PAIRED = (1, 50, bytes([7, 0]))


# -- what is made of it -------------------------------------------------------


def test_operating_data_takes_the_newest_log_entry() -> None:
    data = operating_data({SERVICE_OPERATING_HOURS: 43, SERVICE_CYCLES: 12, 0: 99}, [IMPULSE, PAIRED])
    assert data == OperatingData(
        operating_hours=43,
        cycles=12,
        last_event=LastEvent("impuls_with_clock", datetime(2000, 1, 1, 0, 1, 40, tzinfo=UTC), channel=4),
    )


def test_operating_data_without_anything() -> None:
    assert operating_data({}, []) == OperatingData(None, None, None)


def test_without_a_log_the_last_event_stays() -> None:
    previous = operating_data({}, [IMPULSE])
    assert operating_data({SERVICE_CYCLES: 13}, None, previous) == OperatingData(None, 13, previous.last_event)
    assert operating_data({}, None).last_event is None


def test_unknown_log_tag() -> None:
    assert operating_data({}, [(42, 0, b"")]).last_event == LastEvent(None, datetime(2000, 1, 1, tzinfo=UTC))


# -- reading, against the simulated drive ---------------------------------------


@pytest.fixture
def sim() -> SimDrive:
    return SimDrive(service_data={SERVICE_OPERATING_HOURS: 43, SERVICE_CYCLES: 12}, log=[IMPULSE, PAIRED])


@pytest.fixture
def controller(hass: HomeAssistant, sim: SimDrive):
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(),
        ),
        patch(
            "custom_components.garage_door_ble.controller.establish_connection",
            side_effect=lambda *a, **k: sim.bleak_client(),
        ),
        patch("custom_components.garage_door_ble.controller.asyncio.sleep", AsyncMock()),
    ):
        yield DriveController(hass, sim.paired(ADDRESS), "Garage")


async def test_reads_counters_and_log_in_one_connection(controller: DriveController, sim: SimDrive) -> None:
    service, log = await controller.async_read_operating_data()
    assert service == {SERVICE_OPERATING_HOURS: 43, SERVICE_CYCLES: 12}
    assert log == [IMPULSE, PAIRED]
    assert sim.connections == 1
    assert sim.rejected == []


async def test_counters_survive_a_failing_log(controller: DriveController) -> None:
    async def no_log(self, credentials, **kwargs):
        raise NoAcknowledgement("reading the log")

    with patch.object(DriveClient, "read_log", no_log):
        assert await controller.async_read_operating_data() == ({SERVICE_OPERATING_HOURS: 43, SERVICE_CYCLES: 12}, None)


async def test_a_command_cancels_a_background_read(controller: DriveController, sim: SimDrive) -> None:
    hang, started = asyncio.Event(), asyncio.Event()

    async def slow_read(self, credentials, **kwargs):
        started.set()
        await hang.wait()
        return {}

    with patch.object(DriveClient, "read_service_data", slow_read):
        read = asyncio.create_task(controller.async_read_operating_data())
        await started.wait()
        async with asyncio.timeout(5):  # without giving way it would wait forever
            assert await controller.async_send_channel(4) is True
            with pytest.raises(DriveBusy):
                await read
    assert sim.received_channels == [4]


async def test_a_background_read_does_not_wait_for_a_command(hass: HomeAssistant, controller: DriveController) -> None:
    from custom_components.garage_door_ble.controller import _link

    async with _link(hass, ADDRESS).lock:
        with pytest.raises(DriveBusy):
            await controller.async_read_operating_data()
    with pytest.raises(DriveBusy):  # nor for another background read
        _link(hass, ADDRESS).background = asyncio.current_task()
        try:
            await controller.async_read_properties([1])
        finally:
            _link(hass, ADDRESS).background = None


async def test_cancelling_the_reader_itself_is_no_busy_drive(controller: DriveController) -> None:
    hang, started = asyncio.Event(), asyncio.Event()

    async def slow_read(self, credentials, **kwargs):
        started.set()
        await hang.wait()

    with patch.object(DriveClient, "read_service_data", slow_read):
        read = asyncio.create_task(controller.async_read_operating_data())
        await started.wait()
        read.cancel()
        with pytest.raises(asyncio.CancelledError):
            await read


# -- in Home Assistant ----------------------------------------------------------


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def _run(hass: HomeAssistant, *positions: float, end: float) -> None:
    for position in positions:
        inject(hass, short_packet(position=position, moving=True))
        inject(hass, long_packet(position=position))
    inject(hass, short_packet(position=end))
    inject(hass, long_packet(position=end))


async def test_sensors_after_setup_and_after_a_run(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer
) -> None:
    read = AsyncMock(
        side_effect=[
            ({SERVICE_OPERATING_HOURS: 43, SERVICE_CYCLES: 12}, [PAIRED]),
            ({SERVICE_OPERATING_HOURS: 43, SERVICE_CYCLES: 13}, [IMPULSE, PAIRED]),
        ]
    )
    with patch(READ, read), patch(PROPERTIES, AsyncMock(return_value={})):
        await _setup(hass, entry_with_key)
        assert hass.states.get(HOURS).state == "43"
        assert hass.states.get(HOURS).attributes["unit_of_measurement"] == "h"
        assert hass.states.get(CYCLES).state == "12"
        assert hass.states.get(EVENT).state == "register_root"

        _run(hass, 10, 50, end=100)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert read.await_count == 1  # not right away
        freezer.tick(OPERATING_DATA_AFTER_RUN + 1)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert read.await_count == 2
    assert hass.states.get(CYCLES).state == "13"
    event = hass.states.get(EVENT)
    assert event.state == "impuls_with_clock"
    assert event.attributes["channel"] == 4
    assert event.attributes["time"] == "2000-01-01T00:01:40+00:00"


async def test_a_new_run_postpones_the_read(hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer) -> None:
    read = AsyncMock(return_value=({}, []))
    with patch(READ, read), patch(PROPERTIES, AsyncMock(return_value={})):
        await _setup(hass, entry_with_key)
        _run(hass, 10, end=20)
        await hass.async_block_till_done()
        freezer.tick(OPERATING_DATA_AFTER_RUN / 2)
        async_fire_time_changed(hass)
        inject(hass, short_packet(position=30, moving=True))  # off again
        await hass.async_block_till_done()
        freezer.tick(OPERATING_DATA_AFTER_RUN)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert read.await_count == 1

        inject(hass, short_packet(position=40))  # the second run is over
        await hass.async_block_till_done()
        freezer.tick(OPERATING_DATA_AFTER_RUN + 1)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert read.await_count == 2


async def test_hourly(hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer) -> None:
    read = AsyncMock(return_value=({SERVICE_OPERATING_HOURS: 1}, []))
    with patch(READ, read):
        await _setup(hass, entry_with_key)
        freezer.tick(timedelta(seconds=OPERATING_DATA_INTERVAL + 1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert read.await_count == 2


BUSY = DriveBusy(translation_domain=DOMAIN, translation_key="drive_busy")


async def _later(hass: HomeAssistant, freezer, seconds: float) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_busy_drive_keeps_the_values_and_tries_again_soon(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer
) -> None:
    """E.g. the afterglow is still read when the read after a run is due."""
    read = AsyncMock(side_effect=[({SERVICE_CYCLES: 12}, []), BUSY, ({SERVICE_CYCLES: 13}, [])])
    with patch(READ, read), patch(PROPERTIES, AsyncMock(return_value={})):
        await _setup(hass, entry_with_key)
        _run(hass, 10, end=100)
        await _later(hass, freezer, OPERATING_DATA_AFTER_RUN + 1)
        assert read.await_count == 2
        assert hass.states.get(CYCLES).state == "12"
        await _later(hass, freezer, OPERATING_DATA_AFTER_RUN + 1)
    assert read.await_count == 3
    assert hass.states.get(CYCLES).state == "13"


async def test_failed_first_read_is_tried_once_more(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer
) -> None:
    """After a restart the Bluetooth proxies may not be connected yet."""
    read = AsyncMock(side_effect=[HomeAssistantError("no proxy"), ({SERVICE_OPERATING_HOURS: 43}, [])])
    with patch(READ, read):
        await _setup(hass, entry_with_key)
        assert hass.states.get(HOURS).state == "unavailable"
        await _later(hass, freezer, OPERATING_DATA_RETRY + 1)
    assert hass.states.get(HOURS).state == "43"


async def test_only_one_retry(hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer) -> None:
    read = AsyncMock(side_effect=HomeAssistantError("out of range"))
    with patch(READ, read):
        await _setup(hass, entry_with_key)
        for _ in range(3):
            await _later(hass, freezer, OPERATING_DATA_RETRY + 1)
    assert read.await_count == 2
    assert hass.states.get(HOURS).state == "unavailable"


async def test_busy_drive_before_the_first_read(hass: HomeAssistant, entry_with_key: MockConfigEntry) -> None:
    with patch(READ, AsyncMock(side_effect=BUSY)):
        await _setup(hass, entry_with_key)
    assert hass.states.get(HOURS).state == "unavailable"


async def test_sensors_only_entry_reads_nothing(hass: HomeAssistant, entry_sensors_only: MockConfigEntry) -> None:
    read = AsyncMock()
    with patch(READ, read):
        await _setup(hass, entry_sensors_only)
    read.assert_not_awaited()
    assert hass.states.get(HOURS) is None
    assert hass.states.get("sensor.garage_signal_strength") is not None


# -- pairing window -------------------------------------------------------------


async def test_open_pairing_window_of_a_paired_drive_is_a_repair(
    hass: HomeAssistant, entry_with_key: MockConfigEntry
) -> None:
    issues = ir.async_get(hass)
    with patch(READ, AsyncMock(return_value=({}, []))):
        await _setup(hass, entry_with_key)
        inject(hass, long_packet())
        await hass.async_block_till_done()
        assert issues.async_get_issue(DOMAIN, issue_id(entry_with_key)) is None  # not known yet

        inject(hass, short_packet(pairing_window=True))
        await hass.async_block_till_done()
        issue = issues.async_get_issue(DOMAIN, issue_id(entry_with_key))
        assert issue is not None
        assert issue.severity is ir.IssueSeverity.ERROR
        assert issue.translation_placeholders == {"name": "Garage"}

        inject(hass, long_packet(position=50))  # the long packet alone says nothing about it
        await hass.async_block_till_done()
        assert issues.async_get_issue(DOMAIN, issue_id(entry_with_key)) is not None

        inject(hass, short_packet(pairing_window=False))
        await hass.async_block_till_done()
        assert issues.async_get_issue(DOMAIN, issue_id(entry_with_key)) is None


async def test_reload_keeps_the_repair_disabling_ends_it(hass: HomeAssistant, entry_with_key: MockConfigEntry) -> None:
    issues = ir.async_get(hass)
    with patch(READ, AsyncMock(return_value=({}, []))):
        await _setup(hass, entry_with_key)
        inject(hass, long_packet())
        inject(hass, short_packet(pairing_window=True))
        await hass.async_block_till_done()
        assert issues.async_get_issue(DOMAIN, issue_id(entry_with_key)) is not None
        assert await hass.config_entries.async_reload(entry_with_key.entry_id)
        await hass.async_block_till_done()
        assert issues.async_get_issue(DOMAIN, issue_id(entry_with_key)) is not None
        await hass.config_entries.async_set_disabled_by(entry_with_key.entry_id, ConfigEntryDisabler.USER)
        await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, issue_id(entry_with_key)) is None


async def test_removing_the_entry_removes_the_repair(hass: HomeAssistant, entry_with_key: MockConfigEntry) -> None:
    with patch(READ, AsyncMock(return_value=({}, []))):
        await _setup(hass, entry_with_key)
        inject(hass, long_packet())
        inject(hass, short_packet(pairing_window=True))
        await hass.async_block_till_done()
        assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id(entry_with_key)) is not None
        await hass.config_entries.async_remove(entry_with_key.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id(entry_with_key)) is None


async def test_sensors_only_drive_warns_not(hass: HomeAssistant, entry_sensors_only: MockConfigEntry) -> None:
    """Not paired: an open window is expected, the binary sensor shows it."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id(entry_sensors_only),
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key="pairing_window_open",
    )  # left over from before the key was dropped
    await _setup(hass, entry_sensors_only)
    inject(hass, short_packet(pairing_window=True))
    inject(hass, long_packet())
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id(entry_sensors_only)) is None
    assert hass.states.get("binary_sensor.garage_pairing_window_open").state == "on"
