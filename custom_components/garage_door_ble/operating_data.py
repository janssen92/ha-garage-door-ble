"""Operating data read from the drive: operating hours, door cycles, last event.

Unlike the advertisement this needs a connection and the Tor-Schlüssel. Read
after every finished run (with a delay, the drive is surely in reach then) and
hourly - in the background, so a command always comes first (controller).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import OPERATING_DATA_AFTER_RUN, OPERATING_DATA_INTERVAL, OPERATING_DATA_MAX_AGE, OPERATING_DATA_RETRY
from .controller import DriveBusy, DriveController
from .coordinator import DriveCoordinator
from .drive_lib.device_log import LOG_TAG_NAMES, log_timestamp_to_datetime, parse_log_fields

_LOGGER = logging.getLogger(__name__)

# drive_lib.device_log.SERVICE_TYPE_NAMES
SERVICE_OPERATING_HOURS = 1
SERVICE_CYCLES = 7  # complete door cycles

# Options of the "last event" sensor: the log tags, lower case.
EVENTS = [name.lower() for name in LOG_TAG_NAMES.values()]


@dataclass(frozen=True)
class LastEvent:
    event: str | None  # one of EVENTS, None for a tag we do not know
    time: datetime  # by the drive's clock
    channel: int | None = None  # for relay and impulse events


@dataclass(frozen=True)
class OperatingData:
    operating_hours: int | None
    cycles: int | None
    last_event: LastEvent | None


def operating_data(
    service: dict[int, int], log: list[tuple[int, int, bytes]] | None, previous: OperatingData | None = None
) -> OperatingData:
    """The drive sends its log newest first (seen live). Without a log (it could
    not be read) the previous last event stays."""
    last_event = previous.last_event if log is None and previous is not None else None
    if log:
        tag, timestamp, data = log[0]
        name = LOG_TAG_NAMES.get(tag)
        channel = parse_log_fields(tag, data).get("toggled_channel")
        last_event = LastEvent(
            event=name.lower() if name else None, time=log_timestamp_to_datetime(timestamp), channel=channel
        )
    return OperatingData(
        operating_hours=service.get(SERVICE_OPERATING_HOURS),
        cycles=service.get(SERVICE_CYCLES),
        last_event=last_event,
    )


class OperatingDataCoordinator(DataUpdateCoordinator[OperatingData]):
    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        advertisement: DriveCoordinator,
        controller: DriveController,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{entry.title} operating data",
            update_interval=timedelta(seconds=OPERATING_DATA_INTERVAL),
        )
        self.entry = entry
        self._advertisement = advertisement
        self._controller = controller
        self._was_moving = False
        self._cancel_after_run: CALLBACK_TYPE | None = None  # the next extra read
        self._retrying = False
        self._read_at = 0.0  # time.monotonic() of the last successful read

    async def _async_update_data(self) -> OperatingData:
        if self._may_run():  # also the hourly read: its connection may make the drive drop a stop
            self._read_later(OPERATING_DATA_AFTER_RUN)
            if self.data is not None and time.monotonic() - self._read_at < OPERATING_DATA_MAX_AGE:
                return self.data
            raise UpdateFailed("the door may be running")
        retrying, self._retrying = self._retrying, False
        try:
            service, log = await self._controller.async_read_operating_data()
        except HomeAssistantError as exc:
            if not retrying:  # once: the proxy may not be connected yet, or a command came first
                self._read_later(OPERATING_DATA_RETRY if not isinstance(exc, DriveBusy) else OPERATING_DATA_AFTER_RUN)
                self._retrying = True
            if self.data is not None and time.monotonic() - self._read_at < OPERATING_DATA_MAX_AGE:
                _LOGGER.debug("%s: keeping the last values: %s", self.name, exc)
                return self.data  # the values are not wrong, only older
            raise UpdateFailed(str(exc)) from exc
        self._read_at = time.monotonic()
        return operating_data(service, log, self.data)

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Reads once now, then after every finished run and hourly."""
        remove = self._advertisement.async_add_listener(self._async_on_advertisement)
        # A shutdown does not unload the entry: a pending extra read must not outlive Home Assistant.
        remove_on_stop = self.hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._async_on_hass_stop)
        self.entry.async_create_background_task(self.hass, self.async_refresh(), f"{self.name} first read")

        @callback
        def _stop() -> None:
            remove()
            remove_on_stop()
            self._cancel_timer()

        return _stop

    @callback
    def _async_on_hass_stop(self, _event: Event) -> None:
        self._cancel_timer()

    @callback
    def _async_on_advertisement(self) -> None:
        moving = self._may_run()
        if moving:
            self._cancel_timer()  # the run goes on: read once it is over
        elif self._was_moving:
            self._retrying = False
            self._read_later(OPERATING_DATA_AFTER_RUN)
        self._was_moving = moving

    def _may_run(self) -> bool:
        """The door runs, or it is unclear while its position is known: a "resting"
        status packet came amid a run's positions (seen live). A read's connection
        then made the drive drop a stop. (Nothing known at all, e.g. after a
        restart: no reason to wait.)"""
        moving = self._advertisement.moving
        return moving is True or (moving is None and self._advertisement.position is not None)

    def _read_later(self, delay: float) -> None:
        self._cancel_timer()
        self._cancel_after_run = async_call_later(self.hass, delay, self._async_read_now)

    @callback
    def _async_read_now(self, _now: datetime) -> None:
        self._cancel_after_run = None
        if self._may_run():  # a new run, or it may be one: not now
            self._read_later(OPERATING_DATA_AFTER_RUN)
            return
        self.entry.async_create_background_task(self.hass, self.async_refresh(), f"{self.name} extra read")

    def _cancel_timer(self) -> None:
        if self._cancel_after_run is not None:
            self._cancel_after_run()
            self._cancel_after_run = None
