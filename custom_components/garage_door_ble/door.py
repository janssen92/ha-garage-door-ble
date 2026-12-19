"""The door's own state model (ADR 0003): which command makes sense when.

The same channel does different things depending on the situation - a second
"close" during the close run stops the door, an impulse before the run has
started is swallowed, and the light has no status at all. So Home Assistant
does not pass commands straight through: `decide()` maps (state, command) to
send / ignore / reject, and `Door` keeps track of the command in flight and holds
a stop back until the run is confirmed. The light: `door_light`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from enum import StrEnum
from typing import overload

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback

from .const import (
    CHANNEL_CLOSE,
    CHANNEL_IMPULSE,
    CHANNEL_OPEN,
    CHANNEL_VENTILATION,
    START_CONFIRM_TIMEOUT,
    START_RETRY_AFTER,
    START_RETRY_UNACKNOWLEDGED,
    STOP_CONFIRM_TIMEOUT,
    STOP_END_MARGIN,
    STOP_FRESH_POSITION,
    STOP_LATENCY,
    STOP_LOCKOUT,
    STOP_MIN_SPEED,
    STOP_RETRY_WAIT,
    VENTILATION_POSITION,
)
from .controller import DriveController, Sent
from .coordinator import Direction, DriveCoordinator
from .door_light import DoorLight
from .drive_lib.menu_settings import SUPRAMATIC_E4_PRODUCT_CLASS
from .errors import may_have_gone_out, translated_error

_LOGGER = logging.getLogger(__name__)


class DoorState(StrEnum):
    UNKNOWN = "unknown"
    CLOSED = "closed"
    PARTIAL = "partial"
    OPEN = "open"
    MOVING = "moving"  # running, or a command of ours is not confirmed yet


class Command(StrEnum):
    OPEN = "open"
    CLOSE = "close"
    STOP = "stop"
    VENTILATE = "ventilate"


class Decision(StrEnum):
    SEND = "send"
    IGNORE = "ignore"
    REJECT = "reject"


CHANNEL = {
    Command.OPEN: CHANNEL_OPEN,
    Command.CLOSE: CHANNEL_CLOSE,
    Command.STOP: CHANNEL_IMPULSE,  # verified live to stop a running door
    Command.VENTILATE: CHANNEL_VENTILATION,
}

_TABLE: dict[DoorState, dict[Command, Decision]] = {
    DoorState.CLOSED: {Command.OPEN: Decision.SEND, Command.VENTILATE: Decision.SEND},
    DoorState.PARTIAL: {Command.OPEN: Decision.SEND, Command.CLOSE: Decision.SEND, Command.VENTILATE: Decision.SEND},
    DoorState.OPEN: {Command.CLOSE: Decision.SEND, Command.VENTILATE: Decision.SEND},
    DoorState.MOVING: {Command.STOP: Decision.SEND},
}


def decide(state: DoorState, command: Command) -> Decision:
    """ADR 0003, table "Tor". Resting: a command towards where the door already
    is gets ignored. Moving: only stop. Unknown: nothing."""
    if state in (DoorState.UNKNOWN, DoorState.MOVING):
        return _TABLE.get(state, {}).get(command, Decision.REJECT)
    return _TABLE[state].get(command, Decision.IGNORE)


def door_state(position: float | None, moving: bool | None, command_in_flight: bool) -> DoorState:
    if command_in_flight or moving:
        return DoorState.MOVING
    if position is None or moving is None:
        return DoorState.UNKNOWN
    if position <= 0:
        return DoorState.CLOSED
    if position >= 100:
        return DoorState.OPEN
    return DoorState.PARTIAL


def reject_reason(state: DoorState, product_class: int | None) -> str:
    """Why a command is refused. A drive of another product class never sends its
    position, so its state stays unknown - waiting would not help."""
    if state is DoorState.MOVING:
        return "door_moving"
    if product_class is not None and product_class != SUPRAMATIC_E4_PRODUCT_CLASS:
        return "unsupported_drive"
    return "state_unknown"


class Door:
    """One drive: commands through the state model."""

    def __init__(self, hass: HomeAssistant, coordinator: DriveCoordinator, controller: DriveController) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._controller = controller
        # The last command we sent: what, when we started and when we finished sending.
        self._command: Command | None = None
        self._sends_under_way = 0  # more than one: a send may wait for the controller's lock
        self._stopping = False
        self._command_start = 0.0
        self._command_done = 0.0
        self._confirmed = False  # the last command's run was seen (it may be over by now)
        self._command_direction = Direction.NONE
        self._run_ours = False  # the current run is the one of the last command
        self.light = DoorLight(hass, coordinator, controller, lambda: self.state is DoorState.MOVING)
        self._was_moving = False
        self._listeners: list[CALLBACK_TYPE] = []

    @property
    def _name(self) -> str:
        """For the log: which door (several log at once)."""
        return self._coordinator.entry.title

    def _runs_since(self, start: float) -> bool:
        """The door's position changed since `start` - it really runs.
        (The run may begin while we are still sending.)"""
        return bool(self._coordinator.moving) and self._coordinator.position_time >= start

    def _run_seen_since(self, start: float) -> bool:
        """The door runs, and started after `start`: a position changed, or a
        status packet reported the run. (Right after a restart the positions of
        a run may not come at all, the status packet does.) Enough to know a
        command was taken - not for a stop, which needs a fresh position."""
        moving = bool(self._coordinator.moving)
        coordinator = self._coordinator
        # A position change since `start` proves a run even when it is over by now
        # (a short run, or one whose first new position is already its end) - if it
        # goes where the command sends the door: a late position of the run before
        # may come in after `start`. (0: a status packet came since, it decides.)
        position_changed = coordinator.position_time >= start and coordinator.direction in (
            0,
            self._command_direction,
        )
        return position_changed or (moving and coordinator.status_moving_time >= start)

    def _run_confirmed(self) -> bool:
        return self._run_seen_since(self._command_start)

    def _resting_since(self, start: float) -> bool:
        """Fresh news that the door stands, and nothing of a run since `start`."""
        coordinator = self._coordinator
        return (
            coordinator.status_fresh
            and coordinator.moving is False
            and coordinator.position_time < start
            and coordinator.status_moving_time < start
        )

    @property
    def _command_in_flight(self) -> bool:
        """Sent (or being sent) and neither confirmed nor timed out yet."""
        if self._command in (None, Command.STOP):
            return False
        if self._sends_under_way:
            return True
        if self._confirmed or self._run_confirmed():
            return False
        return time.monotonic() - self._command_done < START_CONFIRM_TIMEOUT

    @property
    def state(self) -> DoorState:
        return door_state(self._coordinator.position, self._coordinator.moving, self._command_in_flight)

    @property
    def direction(self) -> Direction:
        if self.state is not DoorState.MOVING:
            return Direction.NONE
        # Until the run's first position, only the command knows where it goes.
        if self._command_in_flight or (self._run_ours and self._coordinator.position_time < self._command_start):
            return self._command_direction
        return self._coordinator.direction

    async def async_command(self, command: Command) -> None:
        if command is Command.STOP:
            await self._async_stop()
            return
        decision = decide(self.state, command)
        if decision is Decision.IGNORE:
            return
        if decision is Decision.REJECT:
            raise translated_error(reject_reason(self.state, self._coordinator.product_class))
        start, acknowledged = await self._async_send(command)
        latest = start
        # Unacknowledged, the drive most likely dropped it (seen live): no need to wait long.
        retry_after = START_RETRY_AFTER if acknowledged else START_RETRY_UNACKNOWLEDGED
        # Sent, but the door stands: sent once more - if it still stands right
        # before it goes out (during a run the same channel would stop the door).
        if not await self._async_wait_for(lambda: self._run_seen_since(start), retry_after) and self._is_current(
            command, start
        ):
            _LOGGER.debug("%s: %s not taken, sending it once more", self._name, command)
            retry = await self._async_send(command, lambda: self._resting_since(start))
            latest = start if retry is None else retry[0]
        if not await self._async_wait_for(lambda: self._run_seen_since(start), START_CONFIRM_TIMEOUT):
            if self._is_current(command, latest):
                self._command = None
                self._notify()
            raise translated_error("not_started")

    def _is_current(self, command: Command, start: float) -> bool:
        return self._command is command and self._command_start == start

    @overload
    async def _async_send(self, command: Command) -> tuple[float, bool]: ...

    @overload
    async def _async_send(self, command: Command, still_wanted: Callable[[], bool]) -> tuple[float, bool] | None: ...

    async def _async_send(
        self, command: Command, still_wanted: Callable[[], bool] | None = None
    ) -> tuple[float, bool] | None:
        """Sends and books the command. Returns when sending started and whether
        the drive acknowledged it, None if `still_wanted` said no and nothing went out."""
        previous_run_end = self._coordinator.run_end
        previous = (
            self._command,
            self._command_start,
            self._command_done,
            self._confirmed,
            self._command_direction,
            self._run_ours,
        )
        start = time.monotonic()
        self._command, self._command_start, self._confirmed = command, start, False
        self._command_direction, self._run_ours = self._direction_of(command), False
        self._coordinator.run_end = VENTILATION_POSITION if command is Command.VENTILATE else None
        self._sends_under_way += 1
        self._notify()
        try:
            sent = await self._controller.async_send_channel(CHANNEL[command], still_wanted)
        except BaseException as exc:
            # If the drive may have acted on it, it stays "in flight" until the run
            # shows or START_CONFIRM_TIMEOUT passes - so a quick retry is rejected.
            if not may_have_gone_out(exc) and self._is_current(command, start):
                self._command = None
            raise
        finally:
            self._sends_under_way -= 1
            self._command_done = time.monotonic()
            self._notify()
        if sent is not Sent.WITHDRAWN:
            self._coordinator.async_follow_run()  # the run's positions are scan responses
        else:
            if self._is_current(command, start):  # as if it had never been pressed
                self._coordinator.run_end = previous_run_end
                (
                    self._command,
                    self._command_start,
                    self._command_done,
                    self._confirmed,
                    self._command_direction,
                    self._run_ours,
                ) = previous
                self._notify()
            return None
        return start, sent is Sent.ACKNOWLEDGED

    def _direction_of(self, command: Command) -> Direction:
        if command is Command.VENTILATE:
            above = (self._coordinator.position or 0) > VENTILATION_POSITION
            return Direction.CLOSING if above else Direction.OPENING
        return {Command.OPEN: Direction.OPENING, Command.CLOSE: Direction.CLOSING}.get(command, Direction.NONE)

    async def _async_stop(self) -> None:
        """An impulse stops a running door, but starts a resting one and is
        swallowed while the run is starting up. So: only once the run is
        confirmed, and not at all if that takes too long. Connecting takes
        seconds, so right before the impulse goes out it is checked again that
        the door still runs and has not (nearly) arrived. A second stop while
        one is under way, or shortly after, would start the door again -
        ignored."""
        if self.state is not DoorState.MOVING or self._stopping:
            return
        after_stop = self._command is Command.STOP
        if after_stop and time.monotonic() - self._command_done < STOP_LOCKOUT:
            return
        self._stopping = True
        try:
            since = self._command_done if after_stop else self._command_start
            if not await self._async_wait_for(lambda: self._runs_since(since), STOP_CONFIRM_TIMEOUT):
                _LOGGER.debug("%s: stop dropped, the run was not confirmed in time", self._name)
                return
            run_end = self._coordinator.run_end  # sending the stop clears it
            sent = await self._async_send(Command.STOP, lambda: self._stop_still_wanted(since, run_end))
            if sent is None:
                return
            if sent[1]:
                self._coordinator.async_stopped()
                return
            # Not acknowledged: the drive may have dropped it (seen live, the door
            # ran on) or carried it out. Only positions going on tell - then once more.
            done, direction, origin = self._command_done, self._coordinator.direction, self._coordinator.position or 0.0
            if await self._async_wait_for(
                lambda: bool(self._coordinator.moving) and self._coordinator.runs_on_since(done, direction, origin),
                STOP_RETRY_WAIT,
            ):
                _LOGGER.debug("%s: stop not acknowledged and the door runs on, sending it once more", self._name)
                again = await self._async_send(Command.STOP, lambda: self._stop_still_wanted(done, run_end))
                if again is not None and again[1]:
                    self._coordinator.async_stopped()
        finally:
            self._stopping = False

    def _stop_still_wanted(self, since: float, run_end: float | None) -> bool:
        """The door runs right now, not only a while ago, and is not about to arrive
        at an end or where its run ends (`run_end`, the ventilation position)."""
        age = time.monotonic() - self._coordinator.position_time
        # Direction 0: a status packet came after the last position, so it is not
        # known where the door goes - it may be about to arrive.
        if not self._runs_since(since) or age > STOP_FRESH_POSITION or self._coordinator.direction is Direction.NONE:
            _LOGGER.debug(
                "%s: stop dropped: no fresh run (position %.1f s old, direction %s)",
                self._name,
                age,
                self._coordinator.direction,
            )
            return False
        position = self._coordinator.position or 0.0  # set: it changed since `since`
        speed = max(self._coordinator.speed or 0.0, STOP_MIN_SPEED)
        expected = position + self._coordinator.direction * speed * (age + STOP_LATENCY)
        past_run_end = run_end is not None and (expected - run_end) * self._coordinator.direction > -STOP_END_MARGIN
        if past_run_end or not STOP_END_MARGIN < expected < 100 - STOP_END_MARGIN:
            _LOGGER.debug(
                "%s: stop dropped: at %.0f %% %.1f s ago, it may be at its end (%.0f %%)",
                self._name,
                position,
                age,
                expected,
            )
            return False
        return True

    async def _async_wait_for(self, condition: Callable[[], bool], within: float) -> bool:
        """Re-checks `condition` on every advertisement until it holds."""
        changed = asyncio.Event()
        remove = self._coordinator.async_add_listener(changed.set)
        try:
            async with asyncio.timeout(within):
                while not condition():
                    changed.clear()
                    await changed.wait()
        except TimeoutError:
            return False
        finally:
            remove()
        return True

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        remove = self._coordinator.async_add_listener(self._async_on_update)
        stop_light = self.light.async_start()

        @callback
        def _stop() -> None:
            remove()
            stop_light()

        return _stop

    @callback
    def _async_on_update(self) -> None:
        run_ours = self._run_ours
        if self._command not in (None, Command.STOP) and not self._confirmed and self._run_confirmed():
            self._confirmed = True  # stays, even if the run is over before the timeout
            self._run_ours = True
        moving = bool(self._coordinator.moving)
        if self._was_moving and not moving:
            self._run_ours = False
        self._was_moving = moving
        if self._run_ours != run_ours:
            # The cover heard this advertisement before the door did: its direction comes from our run.
            self._notify()

    @callback
    def async_add_listener(self, update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """For entities whose state depends on the model, not only on the advertisement."""
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    def _notify(self) -> None:
        for update in list(self._listeners):
            update()
