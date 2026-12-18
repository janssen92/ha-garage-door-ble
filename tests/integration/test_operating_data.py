"""Operating data (hours, cycles, last event), commands first, pairing-window warning."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HassJob, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from sim_drive import SimDrive

from custom_components.garage_door_ble import controller as controller_module
from custom_components.garage_door_ble.const import (
    DOMAIN,
    OPERATING_DATA_AFTER_RUN,
    OPERATING_DATA_INTERVAL,
    OPERATING_DATA_MAX_AGE,
    OPERATING_DATA_RETRY,
    POSITION_SETTLE_TIME,
    READ_ATTEMPTS,
)
from custom_components.garage_door_ble.controller import DriveBusy, DriveController, Sent
from custom_components.garage_door_ble.drive_lib import Credentials, DriveClient, NoAcknowledgement
from custom_components.garage_door_ble.drive_lib.device_log import SERVICE_COMPLETE_CYCLES, SERVICE_OPERATING_HOURS
from custom_components.garage_door_ble.operating_data import LastEvent, OperatingData, operating_data

from .conftest import ADDRESS, inject, long_packet, short_packet, state_of

HOURS = "sensor.garage_operating_hours"
CYCLES = "sensor.garage_door_cycles"
EVENT = "sensor.garage_last_event"
PROPERTIES = "custom_components.garage_door_ble.controller.DriveController.async_read_properties"
READ = "custom_components.garage_door_ble.controller.DriveController.async_read_operating_data"

IMPULSE = (9, 100, bytes([7, 0, 4]))  # IMPULS_WITH_CLOCK by admin 7 on channel 4
PAIRED = (1, 50, bytes([7, 0]))


# -- what is made of it -------------------------------------------------------


def test_operating_data_takes_the_newest_log_entry() -> None:
    data = operating_data({SERVICE_OPERATING_HOURS: 43, SERVICE_COMPLETE_CYCLES: 12, 0: 99}, [IMPULSE, PAIRED])
    assert data == OperatingData(
        operating_hours=43,
        cycles=12,
        last_event=LastEvent("impuls_with_clock", datetime(2000, 1, 1, 0, 1, 40, tzinfo=UTC), channel=4),
    )


def test_operating_data_without_anything() -> None:
    assert operating_data({}, []) == OperatingData(None, None, None)


def test_without_a_log_the_last_event_stays() -> None:
    previous = operating_data({}, [IMPULSE])
    assert operating_data({SERVICE_COMPLETE_CYCLES: 13}, None, previous) == OperatingData(None, 13, previous.last_event)
    assert operating_data({}, None).last_event is None


def test_unknown_log_tag() -> None:
    assert operating_data({}, [(42, 0, b"")]).last_event == LastEvent(None, datetime(2000, 1, 1, tzinfo=UTC))


# -- reading, against the simulated drive ---------------------------------------


@pytest.fixture
def sim() -> SimDrive:
    return SimDrive(service_data={SERVICE_OPERATING_HOURS: 43, SERVICE_COMPLETE_CYCLES: 12}, log=[IMPULSE, PAIRED])


@pytest.fixture
def controller(hass: HomeAssistant, sim: SimDrive) -> Iterator[DriveController]:
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(),
        ),
        patch(
            "custom_components.garage_door_ble.controller.establish_connection",
            side_effect=lambda *a, **k: sim.bleak_client(),
        ),
    ):
        yield DriveController(hass, sim.paired(ADDRESS), "Garage")


async def test_reads_counters_and_log_in_one_connection(controller: DriveController, sim: SimDrive) -> None:
    service, log = await controller.async_read_operating_data()
    assert service == {SERVICE_OPERATING_HOURS: 43, SERVICE_COMPLETE_CYCLES: 12}
    assert log == [IMPULSE, PAIRED]
    assert sim.connections == 1
    assert sim.rejected == []


async def test_counters_survive_a_failing_log(controller: DriveController) -> None:
    async def no_log(self: DriveClient, credentials: Credentials, **_kwargs: object) -> list[tuple[int, int, bytes]]:
        raise NoAcknowledgement("reading the log")

    with patch.object(DriveClient, "read_log", no_log):
        assert await controller.async_read_operating_data() == (
            {SERVICE_OPERATING_HOURS: 43, SERVICE_COMPLETE_CYCLES: 12},
            None,
        )


async def test_a_command_cancels_a_background_read(controller: DriveController, sim: SimDrive) -> None:
    hang, started = asyncio.Event(), asyncio.Event()

    async def slow_read(self: DriveClient, credentials: Credentials, **_kwargs: object) -> dict[int, int]:
        started.set()
        await hang.wait()
        return {}

    with patch.object(DriveClient, "read_service_data", slow_read):
        read = asyncio.create_task(controller.async_read_operating_data())
        await started.wait()
        async with asyncio.timeout(5):  # without giving way it would wait forever
            assert await controller.async_send_channel(4) is Sent.ACKNOWLEDGED
            with pytest.raises(DriveBusy):
                await read
    assert sim.received_channels == [4]


async def test_a_dropped_read_is_tried_again(controller: DriveController, sim: SimDrive) -> None:
    """Seen live: the drive drops a read now and then, the next one goes through."""
    sim.drop_reads = 1
    service, _log = await controller.async_read_operating_data()
    assert service == {SERVICE_OPERATING_HOURS: 43, SERVICE_COMPLETE_CYCLES: 12}
    assert sim.connections == 2


async def test_reads_are_tried_a_few_times_only(controller: DriveController, sim: SimDrive) -> None:
    sim.drop_reads = READ_ATTEMPTS
    with pytest.raises(HomeAssistantError) as err:
        await controller.async_read_operating_data()
    assert err.value.translation_key == "command_failed"
    assert sim.connections == READ_ATTEMPTS


async def test_no_read_while_a_run_may_be_starting(
    controller: DriveController, sim: SimDrive, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While connected the drive does not advertise: the run's positions would not come."""
    await controller.async_send_channel(4)
    with pytest.raises(DriveBusy):
        await controller.async_read_operating_data()
    assert sim.connections == 1
    monkeypatch.setattr(controller_module, "BACKGROUND_AFTER_COMMAND", 0.0)
    await controller.async_read_operating_data()
    assert sim.connections == 2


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

    cancelled = asyncio.Event()

    async def slow_read(self: DriveClient, credentials: Credentials, **_kwargs: object) -> dict[int, int]:
        started.set()
        try:
            await hang.wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return {}

    with patch.object(DriveClient, "read_service_data", slow_read):
        read = asyncio.create_task(controller.async_read_operating_data())
        await started.wait()
        read.cancel()
        async with asyncio.timeout(5):  # not only once the exchange times out by itself
            with pytest.raises(asyncio.CancelledError):
                await read
    assert cancelled.is_set()  # the exchange with the drive stopped too, it does not hang on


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
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    read = AsyncMock(
        side_effect=[
            ({SERVICE_OPERATING_HOURS: 43, SERVICE_COMPLETE_CYCLES: 12}, [PAIRED]),
            ({SERVICE_OPERATING_HOURS: 43, SERVICE_COMPLETE_CYCLES: 13}, [IMPULSE, PAIRED]),
        ]
    )
    with patch(READ, read), patch(PROPERTIES, AsyncMock(return_value={})):
        await _setup(hass, entry_with_key)
        assert state_of(hass, HOURS).state == "43"
        assert state_of(hass, HOURS).attributes["unit_of_measurement"] == "h"
        assert state_of(hass, CYCLES).state == "12"
        assert state_of(hass, EVENT).state == "register_root"

        _run(hass, 10, 50, end=100)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert read.await_count == 1  # not right away
        freezer.tick(OPERATING_DATA_AFTER_RUN + 1)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert read.await_count == 2
    assert state_of(hass, CYCLES).state == "13"
    event = state_of(hass, EVENT)
    assert event.state == "impuls_with_clock"
    assert event.attributes["channel"] == 4
    assert event.attributes["time"] == "2000-01-01T00:01:40+00:00"


async def test_a_new_run_postpones_the_read(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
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


async def test_hourly(hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory) -> None:
    read = AsyncMock(return_value=({SERVICE_OPERATING_HOURS: 1}, []))
    with patch(READ, read):
        await _setup(hass, entry_with_key)
        freezer.tick(timedelta(seconds=OPERATING_DATA_INTERVAL + 1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert read.await_count == 2


BUSY = DriveBusy(translation_domain=DOMAIN, translation_key="drive_busy")


async def _later(hass: HomeAssistant, freezer: FrozenDateTimeFactory, seconds: float) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_busy_drive_keeps_the_values_and_tries_again_soon(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """E.g. the afterglow is still read when the read after a run is due."""
    read = AsyncMock(side_effect=[({SERVICE_COMPLETE_CYCLES: 12}, []), BUSY, ({SERVICE_COMPLETE_CYCLES: 13}, [])])
    with patch(READ, read), patch(PROPERTIES, AsyncMock(return_value={})):
        await _setup(hass, entry_with_key)
        _run(hass, 10, end=100)
        await _later(hass, freezer, OPERATING_DATA_AFTER_RUN + 1)
        assert read.await_count == 2
        assert state_of(hass, CYCLES).state == "12"
        await _later(hass, freezer, OPERATING_DATA_AFTER_RUN + 1)
    assert read.await_count == 3
    assert state_of(hass, CYCLES).state == "13"


async def test_failed_first_read_is_tried_once_more(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """After a restart the Bluetooth proxies may not be connected yet."""
    read = AsyncMock(side_effect=[HomeAssistantError("no proxy"), ({SERVICE_OPERATING_HOURS: 43}, [])])
    with patch(READ, read):
        await _setup(hass, entry_with_key)
        assert state_of(hass, HOURS).state == "unavailable"
        await _later(hass, freezer, OPERATING_DATA_RETRY + 1)
    assert state_of(hass, HOURS).state == "43"


async def test_only_one_retry(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    read = AsyncMock(side_effect=HomeAssistantError("out of range"))
    with patch(READ, read):
        await _setup(hass, entry_with_key)
        for _ in range(3):
            await _later(hass, freezer, OPERATING_DATA_RETRY + 1)
    assert read.await_count == 2
    assert state_of(hass, HOURS).state == "unavailable"


async def test_failed_reads_keep_the_last_values_for_a_while(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """Seen live: the drive drops a read now and then. The values are not
    wrong, only older - until they are really old."""
    read = AsyncMock(side_effect=[({SERVICE_COMPLETE_CYCLES: 12}, [])] + [HomeAssistantError("dropped")] * 20)
    with patch(READ, read):
        await _setup(hass, entry_with_key)
        assert state_of(hass, CYCLES).state == "12"
        await _later(hass, freezer, OPERATING_DATA_INTERVAL + 1)
        assert read.await_count >= 2
        assert state_of(hass, CYCLES).state == "12"
        await _later(hass, freezer, OPERATING_DATA_MAX_AGE - OPERATING_DATA_INTERVAL - 60)
        assert state_of(hass, CYCLES).state == "12"
        await _later(hass, freezer, OPERATING_DATA_INTERVAL)
    assert state_of(hass, CYCLES).state == "unavailable"


async def test_busy_drive_before_the_first_read(hass: HomeAssistant, entry_with_key: MockConfigEntry) -> None:
    with patch(READ, AsyncMock(side_effect=BUSY)):
        await _setup(hass, entry_with_key)
    assert state_of(hass, HOURS).state == "unavailable"


async def test_sensors_only_entry_reads_nothing(hass: HomeAssistant, entry_sensors_only: MockConfigEntry) -> None:
    read = AsyncMock()
    with patch(READ, read):
        await _setup(hass, entry_sensors_only)
    read.assert_not_awaited()
    assert hass.states.get(HOURS) is None
    assert hass.states.get("sensor.garage_signal_strength") is not None


# -- status bit 6, once read as "pairing window open" ------------------------------


@pytest.mark.parametrize("paired", [True, False])
async def test_the_pairing_window_warning_and_sensor_are_gone(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, entity_registry: er.EntityRegistry, paired: bool
) -> None:
    """Drives send the bit all the time, also while they refuse a pairing: earlier
    versions warned about nothing. Their repair and binary sensor are cleaned up."""
    if not paired:
        hass.config_entries.async_update_entry(entry_with_key, data={})
    issue = f"pairing_window_open_{entry_with_key.entry_id}"
    ir.async_create_issue(
        hass, DOMAIN, issue, is_fixable=False, severity=ir.IssueSeverity.ERROR, translation_key="pairing_window_open"
    )
    entity_registry.async_get_or_create(
        "binary_sensor",
        DOMAIN,
        f"{ADDRESS}_admins_can_be_teached",
        config_entry=entry_with_key,
        suggested_object_id="garage_pairing_window_open",
    )
    with patch(READ, AsyncMock(return_value=({}, []))):
        await _setup(hass, entry_with_key)
        inject(hass, short_packet(status_bit6=True))
        inject(hass, long_packet())
        await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue) is None
    assert entity_registry.async_get_entity_id("binary_sensor", DOMAIN, f"{ADDRESS}_admins_can_be_teached") is None
    assert hass.states.get("binary_sensor.garage_pairing_window_open") is None


@pytest.mark.observed("docs/drive.md: Advertisement - an idle status packet in the middle of a run")
async def test_no_read_while_the_next_run_may_be_going(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """Live: the read after a run came while the next run was going (its positions
    came between "resting" status packets) - and its connection made the drive
    drop a stop."""
    read = AsyncMock(return_value=({}, []))
    with patch(READ, read), patch(PROPERTIES, AsyncMock(return_value={})):
        await _setup(hass, entry_with_key)
        await hass.async_block_till_done(wait_background_tasks=True)
        read.reset_mock()
        _run(hass, 10, end=100)
        await hass.async_block_till_done()
        freezer.tick(OPERATING_DATA_AFTER_RUN - 1)
        async_fire_time_changed(hass)
        inject(hass, short_packet(position=100))  # the next run: "resting" status ...
        inject(hass, long_packet(position=98))  # ... and positions
        await hass.async_block_till_done()
        freezer.tick(2)
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
        assert read.await_count == 0

        await _later(hass, freezer, POSITION_SETTLE_TIME)  # it has settled: a run is over ...
        assert read.await_count == 0
        await _later(hass, freezer, OPERATING_DATA_AFTER_RUN + 1)  # ... read after it as usual
        assert read.await_count == 1


@pytest.mark.observed("docs/drive.md: Advertisement - an idle status packet in the middle of a run")
async def test_no_hourly_read_while_the_door_runs(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """The hourly read is a connection like the read after a run: during a run
    the drive stops advertising, and a stop may be dropped."""
    read = AsyncMock(return_value=({}, []))
    with patch(READ, read), patch(PROPERTIES, AsyncMock(return_value={})):
        await _setup(hass, entry_with_key)
        await hass.async_block_till_done(wait_background_tasks=True)
        read.reset_mock()
        await _later(hass, freezer, OPERATING_DATA_INTERVAL - 2)
        inject(hass, short_packet(position=40, moving=True))
        inject(hass, long_packet(position=40))
        inject(hass, long_packet(position=44))
        await hass.async_block_till_done()
        await _later(hass, freezer, 3)  # the hourly read is due amid the run
        assert read.await_count == 0


@pytest.mark.assumed("values older than OPERATING_DATA_MAX_AGE stay unavailable, also while a run defers the read")
async def test_a_deferred_read_does_not_revive_old_values(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    read = AsyncMock(side_effect=[({SERVICE_COMPLETE_CYCLES: 12}, [])] + [HomeAssistantError("dropped")] * 20)
    with patch(READ, read), patch(PROPERTIES, AsyncMock(return_value={})):
        await _setup(hass, entry_with_key)
        await _later(hass, freezer, OPERATING_DATA_MAX_AGE + 60)
        assert state_of(hass, CYCLES).state == "unavailable"
        for step in range(int(OPERATING_DATA_INTERVAL // 20) + 1):  # an hour of runs: the hourly read is deferred
            inject(hass, short_packet(position=40, moving=True, low_battery=step % 2 == 1))  # changed: reported
            await _later(hass, freezer, 20)
            assert state_of(hass, CYCLES).state == "unavailable"


@pytest.mark.assumed("a pending extra read must not outlive Home Assistant: seen as a lingering timer in the tests")
async def test_a_pending_read_ends_with_home_assistant(hass: HomeAssistant, entry_with_key: MockConfigEntry) -> None:
    from homeassistant.util.async_ import get_scheduled_timer_handles

    with patch(READ, AsyncMock(side_effect=BUSY)):
        await _setup(hass, entry_with_key)

    def pending() -> list[HassJob[..., object]]:
        handles = get_scheduled_timer_handles(hass.loop)
        jobs = [handle._args[-1] for handle in handles if handle._args and not handle.cancelled()]
        return [job for job in jobs if isinstance(job, HassJob) and "_async_read_now" in repr(job)]

    assert pending()  # the read after the busy drive
    await hass.async_stop(force=True)
    assert not pending()
