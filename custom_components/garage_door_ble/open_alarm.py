"""Alarm "Tor offen": warning, alarm and repetition while a door stays open.

A door up to the ventilation threshold is ventilating, not open: it only gets a
single hint (if wanted). Above it the door is open and escalates: warning after
`warning_after`, alarm after `alarm_after`, then again every `repeat` until it
is acknowledged or closed. The integration only fires events - who gets
notified how is up to the user (blueprint).

The logic is pure (`advance`, `acknowledge`, `level`, `next_deadline`, times in
seconds since the epoch, so the state survives a restart); `OpenAlarm` ties it
to the advertisement, a timer and a store.

The alarm follows only a drive that is heard: after a restart until the first
position comes in, and while Home Assistant marks the drive unavailable (out of
reach, Bluetooth off), the door may have been closed meanwhile - no level, no
messages, the stored clock waits.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import DriveCoordinator

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 2

type Seconds = float
type Percent = float
type Timestamp = float
"""Seconds since the epoch: the state survives a restart."""

SAVE_DELAY: Seconds = 5.0


class Phase(StrEnum):
    """Where the door is, as far as the alarm cares."""

    CLOSED = "closed"
    VENTILATING = "ventilating"
    OPEN = "open"


class Level(StrEnum):
    """What the level sensor shows."""

    CLOSED = "closed"
    VENTILATING = "ventilating"
    OPEN = "open"
    WARNING = "warning"
    ALARM = "alarm"


class AlarmEvent(StrEnum):
    VENTILATING = "ventilating"  # the hint
    WARNING = "warning"
    ALARM = "alarm"
    REPEAT = "repeat"
    ACKNOWLEDGED = "acknowledged"
    CLEARED = "cleared"  # no longer open: whatever was notified is over


@dataclass(frozen=True)
class AlarmSettings:
    warning_after: Seconds = 120.0
    alarm_after: Seconds = 300.0
    repeat: Seconds | None = 300.0
    ventilation_max: Percent = 15.0
    ventilation_hint: bool = True


@dataclass(frozen=True)
class AlarmState:
    phase: Phase | None = None
    since: Timestamp = 0.0
    hinted: bool = False
    warned: bool = False
    alarms_sent: int = 0
    acknowledged: bool = False

    @property
    def notified(self) -> bool:
        """Something went out that a "cleared" has to end."""
        return self.hinted or self.warned or self.alarms_sent > 0 or self.acknowledged


def phase_of(position: Percent | None, settings: AlarmSettings) -> Phase | None:
    if position is None:
        return None
    if position <= 0:
        return Phase.CLOSED
    if position <= settings.ventilation_max:
        return Phase.VENTILATING
    return Phase.OPEN


def level(state: AlarmState, now: Timestamp, settings: AlarmSettings) -> Level | None:
    if state.phase is None:
        return None
    if state.phase is not Phase.OPEN:
        return Level(state.phase.value)
    if now >= state.since + settings.alarm_after:
        return Level.ALARM
    if now >= state.since + settings.warning_after:
        return Level.WARNING
    return Level.OPEN


def _alarms_due(state: AlarmState, now: Timestamp, settings: AlarmSettings) -> int:
    """How many alarms (first + repetitions) should have gone out by now."""
    alarm_time = state.since + settings.alarm_after
    if now < alarm_time:
        return 0
    if settings.repeat is None:
        return 1
    return 1 + int((now - alarm_time) // settings.repeat)


def _due(state: AlarmState, now: Timestamp, settings: AlarmSettings) -> tuple[AlarmState, list[AlarmEvent]]:
    if state.phase is Phase.VENTILATING:
        if settings.ventilation_hint and not state.hinted and now >= state.since + settings.warning_after:
            return replace(state, hinted=True), [AlarmEvent.VENTILATING]
        return state, []
    if state.phase is not Phase.OPEN or state.acknowledged:
        return state, []
    due = _alarms_due(state, now, settings)
    if due > state.alarms_sent:
        # After a restart several may be due: one message, no burst.
        return replace(state, alarms_sent=due, warned=True), [
            AlarmEvent.REPEAT if state.alarms_sent else AlarmEvent.ALARM
        ]
    if not state.warned and now >= state.since + settings.warning_after:
        return replace(state, warned=True), [AlarmEvent.WARNING]
    return state, []


def advance(
    state: AlarmState, position: Percent | None, now: Timestamp, settings: AlarmSettings
) -> tuple[AlarmState, list[AlarmEvent]]:
    """The door's position (None: not known right now, the phase stays) at `now`."""
    events: list[AlarmEvent] = []
    phase = phase_of(position, settings)
    if phase is not None and phase is not state.phase:
        if state.notified:
            events.append(AlarmEvent.CLEARED)
        state = AlarmState(phase=phase, since=now)
    state, due = _due(state, now, settings)
    return state, events + due


def acknowledge(state: AlarmState) -> tuple[AlarmState, list[AlarmEvent]]:
    """Only an open door can be acknowledged - also before the warning (left
    open on purpose). Until it is closed nothing more goes out."""
    if state.phase is not Phase.OPEN or state.acknowledged:
        return state, []
    return replace(state, acknowledged=True), [AlarmEvent.ACKNOWLEDGED]


def next_deadline(state: AlarmState, now: Timestamp, settings: AlarmSettings) -> Timestamp | None:
    """The next point after `now` where the level changes or an event is due."""
    candidates: list[Timestamp] = []
    if state.phase is Phase.VENTILATING and settings.ventilation_hint and not state.hinted:
        candidates.append(state.since + settings.warning_after)
    elif state.phase is Phase.OPEN:
        alarm_time = state.since + settings.alarm_after
        candidates += [state.since + settings.warning_after, alarm_time]
        if state.alarms_sent and not state.acknowledged and settings.repeat is not None:
            candidates.append(alarm_time + state.alarms_sent * settings.repeat)
    future = [t for t in candidates if t > now]
    return min(future) if future else None


def to_stored(settings: AlarmSettings, state: AlarmState) -> dict[str, Any]:
    return {"settings": asdict(settings), "state": asdict(state)}


def from_stored(data: dict[str, Any] | None) -> tuple[AlarmSettings, AlarmState]:
    """Unknown or broken data gives the defaults rather than no alarm at all."""
    if not data:
        return AlarmSettings(), AlarmState()
    try:
        settings = AlarmSettings(**data.get("settings", {}))
        raw = dict(data.get("state", {}))
        raw["phase"] = Phase(raw["phase"]) if raw.get("phase") is not None else None
        return settings, AlarmState(**raw)
    except TypeError, ValueError:
        _LOGGER.warning("Stored open-door alarm data unreadable, using defaults")
        return AlarmSettings(), AlarmState()


def migrate_stored(version: int, data: dict[str, Any]) -> dict[str, Any]:
    """Version 1 stored 0 for no repetition and named the sent alarms `alarms`.

    Broken parts stay as they are, so that `from_stored` falls back to the defaults.
    """
    if version >= 2:
        return data
    settings, state = data.get("settings", {}), data.get("state", {})
    if isinstance(settings, dict) and settings.get("repeat") == 0:
        settings = {**settings, "repeat": None}
    if isinstance(state, dict) and "alarms" in state:
        state = {"alarms_sent" if key == "alarms" else key: value for key, value in state.items()}
    return {**data, "settings": settings, "state": state}


class _AlarmStore(Store[dict[str, Any]]):
    async def _async_migrate_func(
        self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]
    ) -> dict[str, Any]:
        return migrate_stored(old_major_version, old_data)


def _store(hass: HomeAssistant, entry: ConfigEntry) -> Store[dict[str, Any]]:
    return _AlarmStore(hass, STORAGE_VERSION, f"{DOMAIN}.open_alarm.{entry.entry_id}")


async def async_remove_stored(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The entry is gone: so are its settings."""
    await _store(hass, entry).async_remove()


@dataclass
class _Listeners:
    changed: list[CALLBACK_TYPE] = field(default_factory=list)
    events: list[Callable[[AlarmEvent], None]] = field(default_factory=list)


class OpenAlarm:
    """One drive's alarm: follows the advertised position and a timer."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, coordinator: DriveCoordinator) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._store = _store(hass, entry)
        self.settings = AlarmSettings()
        self.state = AlarmState()
        self._listeners = _Listeners()
        self._cancel_timer: CALLBACK_TYPE | None = None

    @property
    def _live(self) -> bool:
        """The drive is heard and its position known since the start."""
        return self._coordinator.available and self._coordinator.position is not None

    @property
    def level(self) -> Level | None:
        if not self._live:
            return None
        return level(self.state, dt_util.utcnow().timestamp(), self.settings)

    @property
    def since(self) -> str | None:
        """When the door entered its phase (ISO), None while unknown."""
        if self.state.phase is None or not self._live:
            return None
        return dt_util.utc_from_timestamp(self.state.since).isoformat()

    async def async_load(self) -> None:
        self.settings, self.state = from_stored(await self._store.async_load())

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        remove = self._coordinator.async_add_listener(self._async_update)
        self._async_update()

        @callback
        def _stop() -> None:
            remove()
            self._cancel()

        return _stop

    @callback
    def async_add_listener(self, update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        """`update` after every change of level, state or settings."""
        self._listeners.changed.append(update)
        return lambda: self._listeners.changed.remove(update)

    @callback
    def async_add_event_listener(self, on_event: Callable[[AlarmEvent], None]) -> CALLBACK_TYPE:
        self._listeners.events.append(on_event)
        return lambda: self._listeners.events.remove(on_event)

    @callback
    def async_acknowledge(self) -> None:
        self._apply(*acknowledge(self.state))

    @callback
    def async_set_settings(self, settings: AlarmSettings) -> None:
        self.settings = settings
        self._save()
        self._async_update()

    @callback
    def _async_update(self) -> None:
        if not self._live:
            self._cancel()
            self._notify()
            return
        now = dt_util.utcnow().timestamp()
        self._apply(*advance(self.state, self._coordinator.position, now, self.settings))

    def _save(self) -> None:
        self._store.async_delay_save(lambda: to_stored(self.settings, self.state), SAVE_DELAY)

    def _apply(self, state: AlarmState, events: list[AlarmEvent]) -> None:
        if state != self.state:
            self.state = state
            self._save()
        for event in events:
            for on_event in list(self._listeners.events):
                on_event(event)
        self._schedule()
        self._notify()

    def _notify(self) -> None:
        for update in list(self._listeners.changed):
            update()

    def _schedule(self) -> None:
        self._cancel()
        now = dt_util.utcnow().timestamp()
        if (deadline := next_deadline(self.state, now, self.settings)) is not None:
            self._cancel_timer = async_track_point_in_utc_time(
                self._hass, self._async_timer, dt_util.utc_from_timestamp(deadline)
            )

    @callback
    def _async_timer(self, _now: Any) -> None:
        self._cancel_timer = None
        self._async_update()

    def _cancel(self) -> None:
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None
