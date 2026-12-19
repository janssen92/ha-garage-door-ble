"""The door's state model (ADR 0003): table, cover, ventilation and light."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from unittest.mock import AsyncMock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.garage_door_ble import door as door_module
from custom_components.garage_door_ble.const import (
    CHANNEL_CLOSE,
    CHANNEL_IMPULSE,
    CHANNEL_LIGHT,
    CHANNEL_OPEN,
    CHANNEL_VENTILATION,
    CONF_PRODUCT_ID,
    DEFAULT_AFTERGLOW,
    MENU_AFTERGLOW,
    RUN_SCAN_DURATION,
    VENTILATION_POSITION,
)
from custom_components.garage_door_ble.controller import Sent
from custom_components.garage_door_ble.coordinator import DriveCoordinator
from custom_components.garage_door_ble.door import (
    Command,
    Decision,
    DoorState,
    decide,
    door_state,
    reject_reason,
)
from custom_components.garage_door_ble.door_light import afterglow_seconds
from custom_components.garage_door_ble.drive_lib.errors import DriveDisconnected
from custom_components.garage_door_ble.drive_lib.menu_settings import (
    MenuSetting,
    menu_setting_for_number,
    menu_table_for_product,
)

from .conftest import inject, long_packet, short_packet, state_of

COVER = "cover.garage"
VENTILATION = "button.garage_ventilation_position"
LIGHT = "light.garage_light"

S, X, R = Decision.SEND, Decision.IGNORE, Decision.REJECT
COMMANDS = (Command.OPEN, Command.CLOSE, Command.STOP, Command.VENTILATE)
TABLE = {
    DoorState.CLOSED: (S, X, X, S),
    DoorState.PARTIAL: (S, S, X, S),
    DoorState.OPEN: (X, S, X, S),
    DoorState.MOVING: (R, R, S, R),
    DoorState.UNKNOWN: (R, R, R, R),
}


@pytest.mark.parametrize(
    ("state", "command", "expected"),
    [(state, command, row[i]) for state, row in TABLE.items() for i, command in enumerate(COMMANDS)],
)
@pytest.mark.decided("ADR 0003: own state model")
def test_decision_table(state: DoorState, command: Command, expected: Decision) -> None:
    assert decide(state, command) is expected


@pytest.mark.parametrize(
    ("position", "moving", "in_flight", "expected"),
    [
        (0, False, False, DoorState.CLOSED),
        (11, False, False, DoorState.PARTIAL),
        (100, False, False, DoorState.OPEN),
        (40, True, False, DoorState.MOVING),
        (0, False, True, DoorState.MOVING),
        (None, None, True, DoorState.MOVING),
        (None, False, False, DoorState.UNKNOWN),
        (50, None, False, DoorState.UNKNOWN),
    ],
)
@pytest.mark.decided("ADR 0003: own state model")
def test_door_state(position: float | None, moving: bool | None, in_flight: bool, expected: DoorState) -> None:
    assert door_state(position, moving, in_flight) is expected


@pytest.mark.parametrize(
    ("state", "product_class", "expected"),
    [
        (DoorState.MOVING, 2, "door_moving"),
        (DoorState.UNKNOWN, 2, "state_unknown"),
        (DoorState.UNKNOWN, None, "state_unknown"),
        # Only class 2 sends its position: other drives never get a known state.
        (DoorState.UNKNOWN, 1, "unsupported_drive"),
        (DoorState.MOVING, 1, "door_moving"),
    ],
)
@pytest.mark.decided("ADR 0003: own state model")
def test_reject_reason(state: DoorState, product_class: int | None, expected: str) -> None:
    assert reject_reason(state, product_class) == expected


# -- against a set-up entry ----------------------------------------------------


class Drive:
    """Plays the drive behind the controller: records channels and, on request,
    answers a command with a run (advertisements with changing positions).
    `release` holds a command back as if connecting took a while; `attempts`
    has it already, `channels` only once it went out."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.attempts: list[int] = []
        self.channels: list[int] = []
        self.reaction: dict[int, Callable[[], None]] = {}
        self.release: asyncio.Event | None = None
        self.unacknowledged = 0  # this many commands go out, but the drive drops them

    async def send(self, channel: int, still_wanted: Callable[[], bool] | None = None) -> Sent:
        self.attempts.append(channel)
        if self.release is not None:
            await self.release.wait()
        if still_wanted is not None and not still_wanted():
            return Sent.WITHDRAWN
        self.channels.append(channel)
        if self.unacknowledged:
            self.unacknowledged -= 1
            return Sent.UNACKNOWLEDGED
        if (react := self.reaction.pop(channel, None)) is not None:
            react()
        return Sent.ACKNOWLEDGED

    def at(self, position: float, moving: bool = False) -> None:
        inject(self.hass, short_packet(position=position, moving=moving))
        inject(self.hass, long_packet(position=position))

    def advertises(self, *positions: float) -> Callable[[], None]:
        """A run seen only in long packets: no status packet reports it."""

        def run() -> None:
            for position in positions:
                inject(self.hass, long_packet(position=position))

        return run

    def runs(self, *positions: float) -> Callable[[], None]:
        def run() -> None:
            for position in positions:
                self.at(position, moving=True)

        return run


@pytest.fixture
async def drive(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Drive]:
    monkeypatch.setattr(door_module, "START_CONFIRM_TIMEOUT", 0.2)
    monkeypatch.setattr(door_module, "STOP_CONFIRM_TIMEOUT", 0.2)
    monkeypatch.setattr(door_module, "START_RETRY_AFTER", 0.1)
    fake = Drive(hass)

    async def send(channel: int, still_wanted: Callable[[], bool] | None = None) -> Sent:
        return await fake.send(channel, still_wanted)  # looked up per call, tests may replace it

    with patch("custom_components.garage_door_ble.controller.DriveController.async_send_channel", side_effect=send):
        assert await hass.config_entries.async_setup(entry_with_key.entry_id)
        await hass.async_block_till_done()
        assert entry_with_key.state is ConfigEntryState.LOADED
        yield fake


async def _cover(hass: HomeAssistant, service: str) -> None:
    await hass.services.async_call("cover", service, {"entity_id": COVER}, blocking=True)


async def _settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done()


async def _until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(2):
        while True:
            if condition():
                return
            await asyncio.sleep(0.01)


@pytest.mark.observed("docs/drive.md: Channels - Open runs up, the run starts right after the command")
async def test_open_sends_direction_and_waits_for_the_run(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(0)
    await _settle(hass)
    drive.reaction[CHANNEL_OPEN] = drive.runs(5)
    await _cover(hass, "open_cover")
    assert drive.channels == [CHANNEL_OPEN]
    assert state_of(hass, COVER).state == "opening"


@pytest.mark.observed("docs/drive.md: Channels - Close runs down")
async def test_close_from_partial(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(40)
    await _settle(hass)
    drive.reaction[CHANNEL_CLOSE] = drive.runs(38)
    await _cover(hass, "close_cover")
    assert drive.channels == [CHANNEL_CLOSE]
    assert state_of(hass, COVER).state == "closing"


@pytest.mark.observed("docs/drive.md: Channels - Close during the closing run stops, Open on an open door does nothing")
async def test_towards_where_it_already_is_sends_nothing(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(0)
    await _settle(hass)
    await _cover(hass, "close_cover")
    await _cover(hass, "stop_cover")
    drive.at(100)
    await _settle(hass)
    await _cover(hass, "open_cover")
    assert drive.channels == []


@pytest.mark.decided("ADR 0003: own state model")
async def test_door_that_does_not_start_is_reported(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(0)
    await _settle(hass)
    with pytest.raises(HomeAssistantError) as err:
        await _cover(hass, "open_cover")
    assert err.value.translation_key == "not_started"
    assert state_of(hass, COVER).state == "closed"


@pytest.mark.observed("docs/drive.md: Advertisement - passively a run shows only as status packets")
async def test_run_without_positions_keeps_the_commands_direction(hass: HomeAssistant, drive: Drive) -> None:
    """Right after a restart a run may bring no positions at all, only the status
    packet (seen live: "closed" for 8 s of an opening run)."""
    drive.at(0)
    await _settle(hass)
    drive.reaction[CHANNEL_OPEN] = lambda: inject(hass, short_packet(position=0, moving=True))
    await _cover(hass, "open_cover")  # taken: no "not_started"
    await asyncio.sleep(0.3)  # past START_CONFIRM_TIMEOUT
    await _settle(hass)
    assert state_of(hass, COVER).state == "opening"
    drive.at(100)
    await _settle(hass)
    assert state_of(hass, COVER).state == "open"


@pytest.mark.observed("docs/drive.md: Advertisement - passively, a run shows only as two status packets")
async def test_a_run_confirmed_after_sending_shows_at_once(hass: HomeAssistant, drive: Drive) -> None:
    """The status packet that confirms the run may come only after sending ended, and no position after it."""
    drive.at(0)
    await _settle(hass)
    command = asyncio.create_task(_cover(hass, "open_cover"))
    await _until(lambda: drive.channels == [CHANNEL_OPEN])
    await asyncio.sleep(0)
    inject(hass, short_packet(position=0, moving=True))
    await command
    assert state_of(hass, COVER).state == "opening"


@pytest.mark.decided("ADR 0003: own state model")
async def test_once_the_positions_come_they_tell_the_direction(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(50)
    await _settle(hass)
    drive.reaction[CHANNEL_OPEN] = lambda: inject(hass, short_packet(position=50, moving=True))
    await _cover(hass, "open_cover")
    inject(hass, long_packet(position=48))  # e.g. someone reversed it with the remote control
    await asyncio.sleep(0.3)
    await _settle(hass)
    assert state_of(hass, COVER).state == "closing"


@pytest.mark.observed("docs/drive.md: Channels - a command can be dropped, the door stands")
async def test_a_command_not_taken_is_sent_once_more(hass: HomeAssistant, drive: Drive) -> None:
    """Seen live: the first "close" shortly after a run went out without error, the door stood."""
    drive.at(100)
    await _settle(hass)
    close = asyncio.create_task(_cover(hass, "close_cover"))
    await _until(lambda: bool(drive.channels))
    drive.reaction[CHANNEL_CLOSE] = drive.runs(98, 95)  # the second one is taken
    await close
    assert drive.channels == [CHANNEL_CLOSE, CHANNEL_CLOSE]
    assert state_of(hass, COVER).state == "closing"


@pytest.mark.observed("docs/drive.md: Channels - without acknowledgement the command was dropped")
async def test_an_unacknowledged_command_is_sent_again_soon(
    hass: HomeAssistant, drive: Drive, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seen live: the drive dropped the link right after the command, without
    its gate state - and the door stood. No need to wait START_RETRY_AFTER."""
    monkeypatch.setattr(door_module, "START_RETRY_AFTER", 5.0)
    monkeypatch.setattr(door_module, "START_RETRY_UNACKNOWLEDGED", 0.05)
    drive.at(100)
    await _settle(hass)
    drive.unacknowledged = 1
    drive.reaction[CHANNEL_CLOSE] = drive.runs(98, 95)
    async with asyncio.timeout(1.0):
        await _cover(hass, "close_cover")
    assert drive.channels == [CHANNEL_CLOSE, CHANNEL_CLOSE]
    assert state_of(hass, COVER).state == "closing"


@pytest.mark.observed("docs/drive.md: Channels - Close during the closing run stops")
async def test_an_acknowledged_command_is_not_sent_again_soon(
    hass: HomeAssistant, drive: Drive, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Taken, the run shows within seconds - an early second impulse would stop it."""
    monkeypatch.setattr(door_module, "START_RETRY_AFTER", 5.0)
    monkeypatch.setattr(door_module, "START_RETRY_UNACKNOWLEDGED", 0.05)
    drive.at(100)
    await _settle(hass)
    close = asyncio.create_task(_cover(hass, "close_cover"))
    await asyncio.sleep(0.2)
    assert drive.channels == [CHANNEL_CLOSE]
    drive.runs(98, 95)()
    await close
    assert drive.channels == [CHANNEL_CLOSE]


@pytest.mark.observed("docs/drive.md: Channels - Close during the closing run stops")
async def test_no_second_command_once_the_door_runs(hass: HomeAssistant, drive: Drive) -> None:
    """During the run the same channel would stop the door: checked right before it goes out."""
    drive.at(100)
    await _settle(hass)
    close = asyncio.create_task(_cover(hass, "close_cover"))
    await _until(lambda: bool(drive.channels))
    drive.release = asyncio.Event()  # the second one is still connecting ...
    await _until(lambda: len(drive.attempts) >= 2)
    drive.runs(98)()  # ... when the first one turns out to be taken after all
    drive.release.set()
    await close
    assert drive.channels == [CHANNEL_CLOSE]


@pytest.mark.decided("ADR 0003: own state model")
async def test_no_second_command_without_fresh_news(hass: HomeAssistant, drive: Drive) -> None:
    """Without a fresh status packet it is not known that the door stands."""
    drive.at(100)
    await _settle(hass)
    with (
        patch.object(DriveCoordinator, "status_fresh", property(lambda self: False)),
        pytest.raises(HomeAssistantError) as err,
    ):
        await _cover(hass, "close_cover")
    assert err.value.translation_key == "not_started"
    assert drive.channels == [CHANNEL_CLOSE]


@pytest.mark.decided("ADR 0003: own state model")
async def test_failed_send_leaves_the_state_alone(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(0)
    await _settle(hass)

    async def unreachable(channel: int, still_wanted: Callable[[], bool] | None = None) -> Sent:
        raise HomeAssistantError("out of range")

    with patch.object(drive, "send", unreachable), pytest.raises(HomeAssistantError, match="out of range"):
        await _cover(hass, "open_cover")
    assert state_of(hass, COVER).state == "closed"


@pytest.mark.observed("docs/drive.md: Channels - Close during the closing run stops")
async def test_retry_after_an_unclear_failure_is_rejected(hass: HomeAssistant, drive: Drive) -> None:
    """The drive may have taken the command - a second "close" would stop the door."""
    drive.at(40)
    await _settle(hass)

    async def cut_off(channel: int, still_wanted: Callable[[], bool] | None = None) -> Sent:
        drive.attempts.append(channel)
        raise HomeAssistantError("lost") from DriveDisconnected("sending", outcome_unknown=True)

    with patch.object(drive, "send", cut_off), pytest.raises(HomeAssistantError, match="lost"):
        await _cover(hass, "close_cover")
    with pytest.raises(HomeAssistantError) as err:
        await _cover(hass, "close_cover")
    assert err.value.translation_key == "door_moving"
    assert drive.attempts == [CHANNEL_CLOSE]


@pytest.mark.observed("docs/drive.md: Channels - Close during the closing run stops")
async def test_retry_after_a_cancelled_send_is_rejected(hass: HomeAssistant, drive: Drive) -> None:
    """A cancelled service call (script restarted, automation stopped) may have
    sent the impulse already. A quick "close" again would stop the door."""
    drive.at(40)
    await _settle(hass)
    drive.release = asyncio.Event()
    first = asyncio.create_task(_cover(hass, "close_cover"))
    await asyncio.sleep(0.01)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    drive.release.set()  # a wrongly accepted retry would go out now
    with pytest.raises(HomeAssistantError) as err:
        await _cover(hass, "close_cover")
    assert err.value.translation_key == "door_moving"
    assert drive.attempts == [CHANNEL_CLOSE]


@pytest.mark.observed("docs/drive.md: Channels - Close during the closing run stops")
async def test_second_press_while_sending_is_rejected(hass: HomeAssistant, drive: Drive) -> None:
    """A double click must not reach the drive: a second "close" stops the door."""
    drive.at(40)
    await _settle(hass)
    drive.release = asyncio.Event()
    drive.reaction[CHANNEL_CLOSE] = drive.runs(38)
    first = asyncio.create_task(_cover(hass, "close_cover"))
    await asyncio.sleep(0.01)
    assert state_of(hass, COVER).state == "closing"
    with pytest.raises(HomeAssistantError) as err:
        await _cover(hass, "close_cover")
    assert err.value.translation_key == "door_moving"
    with pytest.raises(HomeAssistantError):
        await _cover(hass, "open_cover")
    drive.release.set()
    await first
    assert drive.channels == [CHANNEL_CLOSE]


@pytest.mark.observed("docs/drive.md: Advertisement - positions of a run need an active scan")
async def test_a_command_starts_an_active_scan(hass: HomeAssistant, drive: Drive, active_scan: AsyncMock) -> None:
    """The run's positions are scan responses - and the stop needs them."""
    drive.at(0)
    await _settle(hass)

    # positions only: no "moving" status packet that would start the scan by itself
    def positions_only() -> None:
        for position in (5, 10):
            inject(hass, long_packet(position=position))

    drive.reaction[CHANNEL_OPEN] = positions_only
    await _cover(hass, "open_cover")
    await _settle(hass)
    assert active_scan.await_args_list[0].args[1] == RUN_SCAN_DURATION


@pytest.mark.observed("docs/drive.md: Channels - impulse during a run: stop")
async def test_stop_on_a_running_door(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(60, moving=True)
    drive.at(55, moving=True)
    await _settle(hass)
    await _cover(hass, "stop_cover")
    assert drive.channels == [CHANNEL_IMPULSE]


@pytest.mark.observed("docs/drive.md: Channels - impulse on a resting door runs")
async def test_second_stop_does_not_restart_the_door(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(60, moving=True)
    drive.at(55, moving=True)
    await _settle(hass)
    drive.release = asyncio.Event()
    first = asyncio.create_task(_cover(hass, "stop_cover"))
    await asyncio.sleep(0.01)
    drive.at(52, moving=True)  # still running while the impulse is on its way
    await _cover(hass, "stop_cover")  # while the first is being sent
    drive.release.set()
    await first
    assert drive.channels == [CHANNEL_IMPULSE]

    # Right after: the advertisement still says "moving", but the position stands.
    drive.release = None
    await _cover(hass, "stop_cover")
    assert drive.channels == [CHANNEL_IMPULSE]


@pytest.mark.assumed("a late advertisement after the stop - not seen yet")
async def test_late_position_after_a_stop_does_not_restart_the_door(hass: HomeAssistant, drive: Drive) -> None:
    """The last position may be advertised after the stop went out."""
    drive.at(60, moving=True)
    drive.at(55, moving=True)
    await _settle(hass)
    await _cover(hass, "stop_cover")
    drive.at(53, moving=True)
    await _settle(hass)
    await _cover(hass, "stop_cover")
    assert drive.channels == [CHANNEL_IMPULSE]


@pytest.mark.observed("docs/drive.md: Channels - impulse on a resting door runs; a command takes 2-4 s")
async def test_stop_dropped_when_the_door_arrived_while_connecting(hass: HomeAssistant, drive: Drive) -> None:
    """Connecting takes seconds; an impulse on the door at its end would start it again."""
    drive.at(80, moving=True)
    drive.at(90, moving=True)
    await _settle(hass)
    drive.release = asyncio.Event()
    stop = asyncio.create_task(_cover(hass, "stop_cover"))
    await asyncio.sleep(0.01)
    drive.at(100)
    await asyncio.sleep(0.01)  # not block_till_done: the stop waits for `release`
    drive.release.set()
    await stop
    assert drive.attempts == [CHANNEL_IMPULSE]
    assert drive.channels == []


@pytest.mark.assumed("STOP_END_MARGIN is not measured")
@pytest.mark.parametrize(("before", "last"), [(90, 97), (10, 3)])
async def test_stop_dropped_close_to_the_end(hass: HomeAssistant, drive: Drive, before: float, last: float) -> None:
    drive.at(before, moving=True)
    drive.at(last, moving=True)
    await _settle(hass)
    await _cover(hass, "stop_cover")
    assert drive.channels == []


@pytest.mark.assumed("the run speed is measured, the margin on it (STOP_MIN_SPEED, STOP_LATENCY) is not")
async def test_stop_dropped_when_the_door_may_have_arrived_unseen(
    hass: HomeAssistant, drive: Drive, freezer: FrozenDateTimeFactory
) -> None:
    """Between two advertisements the door moves on; one may get lost. A closing
    door last seen at 8 % can be at its end when the impulse arrives - and an
    impulse on a door at rest opens it."""
    drive.at(18, moving=True)
    freezer.tick(1.0)
    drive.at(13, moving=True)
    freezer.tick(1.0)
    drive.at(8, moving=True)  # 5 %/s, about the real speed
    await _settle(hass)
    await _cover(hass, "stop_cover")
    assert drive.channels == []


@pytest.mark.assumed("the run speed is measured, the margin on it (STOP_MIN_SPEED, STOP_LATENCY) is not")
async def test_an_almost_stale_position_is_extrapolated_far(
    hass: HomeAssistant, drive: Drive, freezer: FrozenDateTimeFactory
) -> None:
    """Scan finding: a position change up to STOP_FRESH_POSITION old still counts.
    It does, but the door is assumed to have run on at least at STOP_MIN_SPEED:
    last seen at 20 % nearly 3 s ago, it may be closed."""
    drive.at(30, moving=True)
    freezer.tick(1.0)
    drive.at(20, moving=True)
    await _settle(hass)
    freezer.tick(2.9)
    await _cover(hass, "stop_cover")
    assert drive.channels == []


@pytest.mark.assumed("review finding")
async def test_stop_dropped_when_a_status_packet_hid_the_direction(hass: HomeAssistant, drive: Drive) -> None:
    """Review finding: the "moving" status packet after the run's positions
    resets the direction - unknown where the door goes, it may be about to
    arrive at 0 % (a stop there would start it again)."""
    drive.at(40)
    await _settle(hass)
    drive.advertises(25, 10)()
    inject(hass, short_packet(position=10, moving=True))
    await _settle(hass)
    await _cover(hass, "stop_cover")
    assert drive.channels == []


@pytest.mark.assumed("review finding")
async def test_a_late_position_of_the_run_before_confirms_no_command(hass: HomeAssistant, drive: Drive) -> None:
    """Review finding: the end position of the run before, coming in after a
    new command, goes the other way - it proves nothing: "not started". (Not
    resent either: the door was not seen resting since.)"""
    drive.at(50)
    await _settle(hass)
    drive.reaction[CHANNEL_CLOSE] = drive.advertises(60)  # late: the open run before
    with pytest.raises(HomeAssistantError) as err:
        await _cover(hass, "close_cover")
    assert err.value.translation_key == "not_started"
    assert drive.channels == [CHANNEL_CLOSE]


@pytest.mark.assumed("extrapolation is not measured")
async def test_a_fast_door_is_extrapolated_with_its_own_speed(
    hass: HomeAssistant, drive: Drive, freezer: FrozenDateTimeFactory
) -> None:
    drive.at(90, moving=True)
    for position in (70, 50, 30):  # 20 %/s
        freezer.tick(1.0)
        drive.at(position, moving=True)
    freezer.tick(0.5)  # at STOP_MIN_SPEED it would be at 21 %
    await _settle(hass)
    await _cover(hass, "stop_cover")
    assert drive.channels == []


@pytest.mark.assumed("STOP_FRESH_POSITION is not measured")
async def test_stop_dropped_when_the_position_is_old(
    hass: HomeAssistant, drive: Drive, freezer: FrozenDateTimeFactory
) -> None:
    """The "moving" flag stays true for a while; without a fresh position the door may stand already."""
    drive.at(60, moving=True)
    drive.at(55, moving=True)
    await _settle(hass)
    freezer.tick(4)
    await _cover(hass, "stop_cover")
    assert drive.channels == []


@pytest.mark.observed("docs/drive.md: Channels - an impulse within ~2 s after Close was swallowed")
async def test_stop_right_after_close_waits_for_the_run(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(100)
    await _settle(hass)
    drive.release = asyncio.Event()
    close = asyncio.create_task(_cover(hass, "close_cover"))
    await asyncio.sleep(0.01)
    stop = asyncio.create_task(_cover(hass, "stop_cover"))
    await asyncio.sleep(0.01)
    assert drive.attempts == [CHANNEL_CLOSE]  # stop held back

    drive.release.set()
    drive.runs(98, 95)()
    await close
    await stop
    assert drive.channels == [CHANNEL_CLOSE, CHANNEL_IMPULSE]


@pytest.mark.observed("docs/drive.md: Channels - impulse on a resting door runs")
async def test_stop_without_a_confirmed_run_is_dropped(hass: HomeAssistant, drive: Drive) -> None:
    """An impulse on a resting door would start it."""
    drive.at(100)
    await _settle(hass)
    drive.release = asyncio.Event()
    close = asyncio.create_task(_cover(hass, "close_cover"))
    await asyncio.sleep(0.01)
    stop = asyncio.create_task(_cover(hass, "stop_cover"))
    drive.release.set()
    with pytest.raises(HomeAssistantError):
        await close  # never started, not even when sent once more
    await stop
    assert drive.channels == [CHANNEL_CLOSE, CHANNEL_CLOSE]  # no impulse


@pytest.mark.observed(
    "docs/drive.md: Channels - partial opening, docs/drive.md: Advertisement - ventilation position 11 %"
)
async def test_ventilation(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(0)
    await _settle(hass)
    drive.reaction[CHANNEL_VENTILATION] = drive.runs(4)
    await hass.services.async_call("button", "press", {"entity_id": VENTILATION}, blocking=True)
    assert drive.channels == [CHANNEL_VENTILATION]

    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call("button", "press", {"entity_id": VENTILATION}, blocking=True)
    assert err.value.translation_key == "door_moving"


@pytest.mark.decided("ADR 0003: own state model")
async def test_short_run_is_over_when_it_is_over(hass: HomeAssistant, drive: Drive) -> None:
    """The ventilation run takes seconds - afterwards the door is free again."""
    drive.at(0)
    await _settle(hass)
    drive.reaction[CHANNEL_VENTILATION] = drive.runs(4)
    await hass.services.async_call("button", "press", {"entity_id": VENTILATION}, blocking=True)
    drive.at(11)
    await _settle(hass)
    assert state_of(hass, COVER).state == "open"
    drive.reaction[CHANNEL_CLOSE] = drive.runs(9)
    await _cover(hass, "close_cover")
    assert drive.channels == [CHANNEL_VENTILATION, CHANNEL_CLOSE]


@pytest.mark.observed("docs/drive.md: Advertisement - no new status packet after a run to the ventilation position")
async def test_ventilation_is_over_at_its_position(hass: HomeAssistant, drive: Drive) -> None:
    """Seen live: no status packet came after the run (the resting one equals
    the one before it, and Bluetooth only reports changes). The position alone
    would count as settled only after POSITION_SETTLE_TIME."""
    drive.at(0)
    await _settle(hass)
    drive.reaction[CHANNEL_VENTILATION] = drive.advertises(4, 8)
    await hass.services.async_call("button", "press", {"entity_id": VENTILATION}, blocking=True)
    assert state_of(hass, COVER).state == "opening"
    inject(hass, long_packet(position=11))
    await _settle(hass)
    assert state_of(hass, COVER).state == "open"


@pytest.mark.assumed("review finding")
async def test_a_run_over_while_sending_still_counts(hass: HomeAssistant, drive: Drive) -> None:
    """Review finding: the first new position may already be the end - the
    command was taken, not "not started"."""
    drive.at(95)
    await _settle(hass)
    drive.reaction[CHANNEL_OPEN] = drive.advertises(100)
    await _cover(hass, "open_cover")
    assert drive.channels == [CHANNEL_OPEN]
    assert state_of(hass, COVER).state == "open"


@pytest.mark.assumed("review finding")
async def test_the_ventilation_end_is_forgotten_with_the_next_run(hass: HomeAssistant, drive: Drive) -> None:
    """Review finding: after ventilating, the remote control opens and closes -
    passing 11 % is no end then."""
    drive.at(0)
    await _settle(hass)
    drive.reaction[CHANNEL_VENTILATION] = drive.advertises(4, 8, VENTILATION_POSITION)
    await hass.services.async_call("button", "press", {"entity_id": VENTILATION}, blocking=True)
    for position in (30, 60, 30):  # remote control: up, then down
        inject(hass, long_packet(position=position))
    inject(hass, long_packet(position=VENTILATION_POSITION))
    await _settle(hass)
    assert state_of(hass, COVER).state == "closing"


@pytest.mark.decided("ADR 0003: own state model")
async def test_a_run_without_status_is_over_at_the_end(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(100)
    await _settle(hass)
    drive.reaction[CHANNEL_CLOSE] = drive.advertises(90, 50)
    await _cover(hass, "close_cover")
    assert state_of(hass, COVER).state == "closing"
    inject(hass, long_packet(position=0))
    await _settle(hass)
    assert state_of(hass, COVER).state == "closed"


@pytest.mark.decided("ADR 0003: own state model")
async def test_passing_the_ventilation_position_is_no_end(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(100)
    await _settle(hass)
    drive.reaction[CHANNEL_CLOSE] = drive.advertises(90, 50)
    await _cover(hass, "close_cover")
    inject(hass, long_packet(position=VENTILATION_POSITION))
    await _settle(hass)
    assert state_of(hass, COVER).state == "closing"


@pytest.mark.assumed("a lost moving status packet - not seen yet")
async def test_one_position_change_after_a_resting_status_is_unclear(hass: HomeAssistant, drive: Drive) -> None:
    """The run's "moving" status may be lost: a second "close" would stop a
    closing door. Nor may a stop go out - the door may stand."""
    drive.at(50)
    await _settle(hass)
    inject(hass, long_packet(position=45))
    await _settle(hass)
    for service in ("close_cover", "stop_cover", "open_cover"):
        with contextlib.suppress(HomeAssistantError):
            await _cover(hass, service)
    assert drive.channels == []
    inject(hass, long_packet(position=40))  # twice: it runs
    await _settle(hass)
    assert state_of(hass, COVER).state == "closing"


@pytest.mark.decided("ADR 0003: own state model")
async def test_a_run_from_the_remote_control_has_no_old_direction(hass: HomeAssistant, drive: Drive) -> None:
    """After a close run, the remote control opens: until the first position
    the cover must not show "closing"."""
    drive.at(100)
    await _settle(hass)
    drive.reaction[CHANNEL_CLOSE] = drive.runs(90, 50)
    await _cover(hass, "close_cover")
    drive.at(0)
    await _settle(hass)
    inject(hass, short_packet(position=0, moving=True))
    await _settle(hass)
    assert state_of(hass, COVER).state != "closing"


@pytest.mark.assumed("ventilation from above not tried on the drive yet")
async def test_ventilation_from_above_closes(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(100)
    await _settle(hass)
    drive.release = asyncio.Event()
    press = asyncio.create_task(hass.services.async_call("button", "press", {"entity_id": VENTILATION}, blocking=True))
    await asyncio.sleep(0.01)
    assert state_of(hass, COVER).state == "closing"
    drive.reaction[CHANNEL_VENTILATION] = drive.runs(95)
    drive.release.set()
    await press


async def _light(hass: HomeAssistant, service: str) -> None:
    await hass.services.async_call("light", service, {"entity_id": LIGHT}, blocking=True)


@pytest.mark.observed("docs/drive.md: Advertisement - the light has no state; docs/drive.md: Channels - Light toggles")
async def test_light_is_a_switch_with_assumed_state(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(0)
    await _settle(hass)
    assert state_of(hass, LIGHT).state == "off"
    assert state_of(hass, LIGHT).attributes["assumed_state"] is True

    await _light(hass, "turn_on")
    await _light(hass, "turn_on")  # already on: the toggle must not be sent again
    assert state_of(hass, LIGHT).state == "on"
    await _light(hass, "turn_off")
    assert state_of(hass, LIGHT).state == "off"
    assert drive.channels == [CHANNEL_LIGHT, CHANNEL_LIGHT]


@pytest.mark.observed("docs/drive.md: Channels - Light toggles")
async def test_unacknowledged_light_is_reported_not_resent(hass: HomeAssistant, drive: Drive) -> None:
    """It toggles: sent again, a command carried out after all would be undone."""
    drive.at(0)
    await _settle(hass)
    drive.unacknowledged = 1
    with pytest.raises(HomeAssistantError) as err:
        await _light(hass, "turn_on")
    assert err.value.translation_key == "light_not_acknowledged"
    assert drive.channels == [CHANNEL_LIGHT]
    # It may have toggled or not: unknown, so either command goes out.
    assert state_of(hass, LIGHT).state == "unknown"
    await _light(hass, "turn_off")
    assert drive.channels == [CHANNEL_LIGHT, CHANNEL_LIGHT]
    assert state_of(hass, LIGHT).state == "off"


@pytest.mark.assumed("a toggle may have gone out before the link broke")
async def test_light_cut_off_while_sending_is_unknown(hass: HomeAssistant, drive: Drive) -> None:
    """The toggle may have gone out: the old state is no longer known, so either command goes out."""
    drive.at(0)
    await _settle(hass)

    async def cut_off(channel: int, still_wanted: Callable[[], bool] | None = None) -> Sent:
        drive.attempts.append(channel)
        raise HomeAssistantError("lost") from DriveDisconnected("sending", outcome_unknown=True)

    with patch.object(drive, "send", cut_off), pytest.raises(HomeAssistantError, match="lost"):
        await _light(hass, "turn_on")
    assert state_of(hass, LIGHT).state == "unknown"
    await _light(hass, "turn_off")
    assert drive.channels == [CHANNEL_LIGHT]
    assert state_of(hass, LIGHT).state == "off"


@pytest.mark.observed("docs/drive.md: Channels - Light toggles")
async def test_two_quick_light_commands_toggle_once(hass: HomeAssistant, drive: Drive) -> None:
    """Double click, or an automation and a user at once: both "on" must not
    each send a toggle - the light would be off, shown on."""
    drive.at(0)
    await _settle(hass)
    drive.release = asyncio.Event()
    first = asyncio.create_task(_light(hass, "turn_on"))
    second = asyncio.create_task(_light(hass, "turn_on"))
    await _until(lambda: bool(drive.attempts))
    drive.release.set()
    await asyncio.gather(first, second)
    assert drive.channels == [CHANNEL_LIGHT]
    assert state_of(hass, LIGHT).state == "on"


@pytest.mark.observed("docs/drive.md: Channels - a run takes over the light")
async def test_light_follows_a_run_and_goes_off_after_the_afterglow(
    hass: HomeAssistant, drive: Drive, freezer: FrozenDateTimeFactory
) -> None:
    drive.at(0)
    await _settle(hass)
    drive.runs(10, 30)()
    await _settle(hass)
    assert state_of(hass, LIGHT).state == "on"

    with pytest.raises(HomeAssistantError) as err:
        await _light(hass, "turn_off")  # the drive ignores the light while running
    assert err.value.translation_key == "door_moving"

    drive.at(100)
    await _settle(hass)
    freezer.tick(DEFAULT_AFTERGLOW - 1)
    async_fire_time_changed(hass)
    await _settle(hass)
    assert state_of(hass, LIGHT).state == "on"
    freezer.tick(2)
    async_fire_time_changed(hass)
    await _settle(hass)
    assert state_of(hass, LIGHT).state == "off"
    assert drive.channels == []


@pytest.mark.decided("ADR 0003: own state model")
async def test_light_state_survives_a_restart(hass: HomeAssistant, entry_with_key: MockConfigEntry) -> None:
    mock_restore_cache(hass, [State(LIGHT, "on")])
    assert await hass.config_entries.async_setup(entry_with_key.entry_id)
    inject(hass, long_packet(position=0))
    await hass.async_block_till_done()
    assert state_of(hass, LIGHT).state == "on"


@pytest.mark.observed("docs/drive.md: Channels - a run takes over the light")
async def test_restored_light_goes_off_after_the_afterglow(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    mock_restore_cache(hass, [State(LIGHT, "on")])
    assert await hass.config_entries.async_setup(entry_with_key.entry_id)
    inject(hass, long_packet(position=0))
    await hass.async_block_till_done()
    freezer.tick(DEFAULT_AFTERGLOW + 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state_of(hass, LIGHT).state == "off"


def _sm4_afterglow() -> MenuSetting:
    table = menu_table_for_product(2, 2)
    assert table is not None
    setting = menu_setting_for_number(table.settings, MENU_AFTERGLOW)
    assert setting is not None
    return setting


SM4_AFTERGLOW = _sm4_afterglow()


@pytest.mark.assumed("menu 26 values besides 60 s not read on the drive")
@pytest.mark.parametrize(("value", "seconds"), [(0, 0.0), (1, 30.0), (2, 60.0), (6, 600.0), (42, None), (None, None)])
def test_afterglow_seconds(value: int | None, seconds: float | None) -> None:
    assert afterglow_seconds(SM4_AFTERGLOW, value) == seconds


@pytest.mark.decided("read menu 26 instead of a fixed time")
async def test_afterglow_is_read_from_the_drive_after_the_first_run(
    hass: HomeAssistant, drive: Drive, freezer: FrozenDateTimeFactory
) -> None:
    read = AsyncMock(return_value={SM4_AFTERGLOW.menu_group: 3})  # 120 s
    with patch("custom_components.garage_door_ble.controller.DriveController.async_read_properties", read):
        drive.at(0)
        await _settle(hass)
        drive.runs(10, 30)()
        await _settle(hass)
        drive.at(100)
        await hass.async_block_till_done(wait_background_tasks=True)
        read.assert_awaited_once_with([SM4_AFTERGLOW.menu_group])

        # This run still used the default, the next one uses the drive's 120 s.
        freezer.tick(DEFAULT_AFTERGLOW + 1)
        async_fire_time_changed(hass)
        await _settle(hass)
        assert state_of(hass, LIGHT).state == "off"

        drive.runs(90, 70)()
        await _settle(hass)
        drive.at(0)
        await hass.async_block_till_done(wait_background_tasks=True)
        freezer.tick(DEFAULT_AFTERGLOW + 1)
        async_fire_time_changed(hass)
        await _settle(hass)
        assert state_of(hass, LIGHT).state == "on"
        freezer.tick(120)
        async_fire_time_changed(hass)
        await _settle(hass)
        assert state_of(hass, LIGHT).state == "off"
    read.assert_awaited_once()


@pytest.mark.decided("read menu 26 instead of a fixed time")
async def test_failed_afterglow_read_is_retried_after_the_next_run(hass: HomeAssistant, drive: Drive) -> None:
    read = AsyncMock(side_effect=[HomeAssistantError("out of range"), {SM4_AFTERGLOW.menu_group: 1}])
    with patch("custom_components.garage_door_ble.controller.DriveController.async_read_properties", read):
        for start, end in ((0, 100), (100, 0)):
            drive.runs(start + 1 if start == 0 else start - 1)()
            await _settle(hass)
            drive.at(end)
            await hass.async_block_till_done(wait_background_tasks=True)
    assert read.await_count == 2


@pytest.mark.decided("only known drives are asked for menus")
async def test_afterglow_of_an_unknown_drive_is_not_read(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, drive: Drive
) -> None:
    read = AsyncMock()
    hass.config_entries.async_update_entry(entry_with_key, data={**entry_with_key.data, CONF_PRODUCT_ID: 99})
    with patch("custom_components.garage_door_ble.controller.DriveController.async_read_properties", read):
        drive.runs(1)()
        await _settle(hass)
        drive.at(100)
        await hass.async_block_till_done(wait_background_tasks=True)
    read.assert_not_awaited()


@pytest.mark.observed("docs/drive.md: Advertisement - a full run took 18 s up and 22 s down")
async def test_a_stop_low_on_a_closing_run_goes_out(
    hass: HomeAssistant, drive: Drive, freezer: FrozenDateTimeFactory
) -> None:
    """Live: a stop pressed at ~30 % on a closing door (positions as seen, ~4.7 %/s)
    was dropped as "about to arrive" - the door was assumed to run 15 %/s."""
    for tick, position in ((0.0, 32), (0.23, 31), (0.26, 30), (0.2, 29), (0.66, 25), (0.26, 24)):
        freezer.tick(tick)
        drive.at(position, moving=True)
    await _settle(hass)
    freezer.tick(0.41)  # connecting
    await _cover(hass, "stop_cover")
    assert drive.channels == [CHANNEL_IMPULSE]


@pytest.mark.observed("docs/drive.md: Advertisement - no new status packet after a stop")
async def test_an_acknowledged_stop_ends_the_run_at_once(hass: HomeAssistant, drive: Drive) -> None:
    """Live: after a stop the cover showed "opening" for 13 s - no status packet
    came to say the door stood, only the positions settling did."""
    drive.at(40, moving=True)
    drive.at(44, moving=True)
    await _settle(hass)
    await _cover(hass, "stop_cover")
    await _settle(hass)
    assert state_of(hass, COVER).state == "open"
    # It does run on (the impulse was swallowed): the positions say so.
    drive.advertises(46, 48)()
    await _settle(hass)
    assert state_of(hass, COVER).state == "opening"


@pytest.mark.observed("docs/drive.md: Channels - a stop that got no acknowledgement, the door ran on")
async def test_an_unacknowledged_stop_is_sent_again_while_the_door_runs(hass: HomeAssistant, drive: Drive) -> None:
    drive.at(80, moving=True)
    drive.at(75, moving=True)
    await _settle(hass)
    drive.unacknowledged = 1
    stop = asyncio.create_task(_cover(hass, "stop_cover"))
    await _until(lambda: len(drive.channels) == 1)
    drive.advertises(72, 70)()  # it runs on
    await stop
    assert drive.channels == [CHANNEL_IMPULSE, CHANNEL_IMPULSE]


@pytest.mark.observed("docs/drive.md: Channels - impulse on a resting door runs")
async def test_an_unacknowledged_stop_is_not_sent_again_without_news(
    hass: HomeAssistant, drive: Drive, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unacknowledged, the drive may have stopped all the same: without a new
    position a second impulse could start the door again."""
    monkeypatch.setattr(door_module, "STOP_RETRY_WAIT", 0.1, raising=False)
    drive.at(80, moving=True)
    drive.at(75, moving=True)
    await _settle(hass)
    drive.unacknowledged = 1
    await _cover(hass, "stop_cover")
    assert drive.channels == [CHANNEL_IMPULSE]


@pytest.mark.assumed("an unacknowledged stop may have been carried out all the same")
@pytest.mark.parametrize(
    "after",
    [
        (74,),  # only the final position comes
        (74, 75),  # and an older one late, via a second proxy (docs/drive.md: positions out of order)
        (76, 74),  # the older one first, then the final one
    ],
)
async def test_an_unacknowledged_stop_is_not_sent_again_on_the_final_position(
    hass: HomeAssistant, drive: Drive, monkeypatch: pytest.MonkeyPatch, after: tuple[float, ...]
) -> None:
    """The final position of a stopped door is no proof that it runs on: a
    second impulse would start it again."""
    monkeypatch.setattr(door_module, "STOP_RETRY_WAIT", 0.3, raising=False)
    drive.at(80, moving=True)
    drive.at(75, moving=True)
    await _settle(hass)
    drive.unacknowledged = 1
    stop = asyncio.create_task(_cover(hass, "stop_cover"))
    await _until(lambda: len(drive.channels) == 1)
    drive.advertises(*after)()
    await stop
    assert drive.channels == [CHANNEL_IMPULSE]


@pytest.mark.assumed("positions settle after POSITION_SETTLE_TIME, as without a stop")
async def test_after_an_acknowledged_stop_a_new_run_ends_when_the_positions_settle(
    hass: HomeAssistant, drive: Drive, freezer: FrozenDateTimeFactory
) -> None:
    drive.at(40, moving=True)
    drive.at(44, moving=True)
    await _settle(hass)
    freezer.tick(0.5)
    await _cover(hass, "stop_cover")
    drive.advertises(46, 48)()
    await _settle(hass)
    assert state_of(hass, COVER).state == "opening"
    freezer.tick(11)
    async_fire_time_changed(hass)
    await _settle(hass)
    assert state_of(hass, COVER).state == "open"


@pytest.mark.assumed("the entities follow the coordinator without a new advertisement")
async def test_the_end_of_the_stop_window_is_shown_without_news(
    hass: HomeAssistant, drive: Drive, freezer: FrozenDateTimeFactory
) -> None:
    """A position change late in the window after a stop counts once the window is
    over - the cover must show it then, not only when the position settles."""
    drive.at(40, moving=True)
    freezer.tick(5)  # the last status packet came well before the stop
    drive.advertises(44)()
    await _settle(hass)
    freezer.tick(0.5)
    await _cover(hass, "stop_cover")
    freezer.tick(29)
    drive.advertises(45)()
    await _settle(hass)
    assert state_of(hass, COVER).state == "open"
    freezer.tick(1.5)
    async_fire_time_changed(hass)
    await _settle(hass)
    assert state_of(hass, COVER).state == "opening"


@pytest.mark.assumed("an impulse on a door resting at the ventilation position starts it, as at its ends")
async def test_stop_dropped_when_the_door_may_have_reached_the_ventilation_position(
    hass: HomeAssistant, drive: Drive, freezer: FrozenDateTimeFactory
) -> None:
    drive.at(0)
    await _settle(hass)
    drive.reaction[CHANNEL_VENTILATION] = drive.advertises(3)
    await hass.services.async_call("button", "press", {"entity_id": VENTILATION}, blocking=True)
    freezer.tick(1.0)
    inject(hass, long_packet(position=8))  # 5 %/s: at 11 % within the stop latency
    await _settle(hass)
    await _cover(hass, "stop_cover")
    assert drive.channels == [CHANNEL_VENTILATION]


@pytest.mark.assumed("the ventilation position is no end: a stop well before it goes out")
async def test_a_stop_well_before_the_ventilation_position_goes_out(
    hass: HomeAssistant, drive: Drive, freezer: FrozenDateTimeFactory
) -> None:
    drive.at(100)
    await _settle(hass)
    drive.reaction[CHANNEL_VENTILATION] = drive.advertises(95)
    await hass.services.async_call("button", "press", {"entity_id": VENTILATION}, blocking=True)
    freezer.tick(1.0)
    inject(hass, long_packet(position=90))
    await _settle(hass)
    await _cover(hass, "stop_cover")
    assert drive.channels == [CHANNEL_VENTILATION, CHANNEL_IMPULSE]
