"""Passive data plane: the drive's state, read from its BLE advertisement.

No connection and no key needed. The drive splits its advertisement across a
short "status" packet and a long packet (position, maintenance, serial), and
Home Assistant hands us one manufacturer-data payload per advertisement - so
the latest payload of each kind is kept and both are parsed together, exactly
what `AdvertisementInfo.from_scan` expects. A resting drive repeats one of the
two unchanged (which one depends on the scanner), and Bluetooth reports a
repeated packet only once - hence the status flags can be old; see `moving`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from datetime import datetime
from enum import IntEnum
from typing import NamedTuple

from homeassistant.components.bluetooth import (
    BluetoothChange,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
)
from homeassistant.components.bluetooth.passive_update_coordinator import PassiveBluetoothDataUpdateCoordinator
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_call_later

from .const import (
    ACTIVE_SCAN_DURATION,
    CONF_PRODUCT_CLASS,
    CONF_PRODUCT_ID,
    CONF_PRODUCT_NAME,
    CONF_SERIAL_NO,
    DOMAIN,
    MANUFACTURER_ID,
    POSITION_SETTLE_TIME,
    RUN_SCAN_DURATION,
    RUN_SCAN_ROUNDS,
    SPEED_MIN_INTERVAL,
    STATUS_PACKET_TTL,
)
from .drive_lib import AdvertisementInfo
from .drive_lib.advertisement import LONG_PACKET_MIN_LEN
from .scan import async_scan

_LOGGER = logging.getLogger(__name__)


class Sample(NamedTuple):
    time: float  # time.monotonic()
    position: float


class Direction(IntEnum):
    """A sign: positions grow while opening."""

    CLOSING = -1
    NONE = 0
    OPENING = 1


class DriveCoordinator(PassiveBluetoothDataUpdateCoordinator):
    """Accumulates the two advertisement packets of one drive."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        assert entry.unique_id is not None
        super().__init__(
            hass,
            _LOGGER,
            entry.unique_id,
            BluetoothScanningMode.PASSIVE,
            # Advertisements from non-connectable proxies are just as good for
            # the sensors; control looks for a connectable path separately.
            connectable=False,
        )
        self.entry = entry
        self.product_class: int | None = entry.data.get(CONF_PRODUCT_CLASS)
        self.info: AdvertisementInfo | None = None
        self._short_packet: bytes | None = None
        self._short_packet_time = 0.0
        self._long_packet: bytes | None = None
        self._position: float | None = None
        self._position_time = 0.0
        self._speed: float | None = None
        self._speed_from: Sample | None = None
        self._stop_acknowledged_time = 0.0
        self._changes_since_status = 0
        self._changes: deque[Sample] = deque(maxlen=16)
        self.direction = Direction.NONE
        self._cancel_recheck: CALLBACK_TYPE | None = None
        self._status_moving = False  # the status packet's in_action flag
        self._status_moving_time = 0.0
        self._run_scan: asyncio.Task[None] | None = None
        # Where the run of the last command ends short of 0/100 % (ventilation), else None.
        self.run_end: float | None = None

    @property
    def position(self) -> float | None:
        return self.info.opening_progress_percent if self.info else None

    async def async_request_long_packet(self) -> None:
        """Run an active scan, so the drive answers with its long packet.

        Bus-wide and shared: concurrent requests of several drives become one
        scan. Returns when the scan window is over."""
        await async_scan(self.hass, ACTIVE_SCAN_DURATION)

    @callback
    def async_follow_run(self) -> None:
        """Active scans while the door runs, so its positions come in."""
        if self._run_scan is None or self._run_scan.done():
            self._run_scan = self.entry.async_create_background_task(
                self.hass, self._async_follow_run(), f"{self.address} run scan"
            )

    async def _async_follow_run(self) -> None:
        for _ in range(RUN_SCAN_ROUNDS):
            await async_scan(self.hass, RUN_SCAN_DURATION)
            if not self._status_moving:
                return

    @property
    def speed(self) -> float | None:
        """%/s between the last two position changes of the current run, None if unknown."""
        return self._speed

    @property
    def position_time(self) -> float:
        """time.monotonic() of the last position change, 0 if none seen yet."""
        return self._position_time

    def runs_on_since(self, start: float, direction: Direction, origin: float) -> bool:
        """Two positions since `start` beyond `origin` (where the door was then), the
        later one further in `direction`: the door runs on. One may be where a run
        ended, and positions come out of order (two proxies): a late older one is
        not beyond `origin`."""
        positions = [c.position for c in self._changes if c.time >= start and (c.position - origin) * direction > 0]
        return len(positions) >= 2 and (positions[-1] - positions[0]) * direction > 0

    @property
    def status_moving_time(self) -> float:
        """time.monotonic() of the last status packet that reported a run, 0 if none.
        A repeated packet is reported only once: one received after a command
        means a run that started after it."""
        return self._status_moving_time

    @property
    def status_fresh(self) -> bool:
        return self._short_packet is not None and time.monotonic() - self._short_packet_time < STATUS_PACKET_TTL

    @property
    def moving(self) -> bool | None:
        """The status packet's `in_action` flag while it is fresh, otherwise
        whether the position changed recently. None until anything is known.

        A run whose "moving" status packet got lost must not look idle: once the
        position changed twice since the last "resting" status packet, it wins.
        After one change it is unclear - the final position and the final status
        of a run arrive in either order - so None (unknown) until the position
        settles: a command now could stop a running door or start a resting one.
        For the same reason a "resting" status packet amid the positions of a run
        (seen live) is no end: unclear, and moving again with the next positions.
        An acknowledged stop counts like a fresh "resting" status packet: the
        drive sends none after it for many seconds (seen live)."""
        if self.info is None:
            return None
        position_recent = (
            self._position is not None
            and time.monotonic() - self._position_time < POSITION_SETTLE_TIME
            and not self._at_run_end(self._position)
        )
        now = time.monotonic()
        if (
            self._stop_acknowledged_time > self._short_packet_time
            and now - self._stop_acknowledged_time < STATUS_PACKET_TTL
        ):
            return self._changes_since_status >= 2 and position_recent
        if self.status_fresh and self.info.in_action is not None:
            if self.info.in_action or not position_recent:
                return self.info.in_action
            return True if self._changes_since_status >= 2 else None
        if self._position is None:
            return None
        return position_recent

    @callback
    def async_stopped(self) -> None:
        """The drive acknowledged a stop: the run is over unless the positions go on."""
        self._stop_acknowledged_time = time.monotonic()
        self._changes_since_status = 0
        self.async_update_listeners()
        self._schedule_recheck()

    def _at_run_end(self, position: float) -> bool:
        """A door at an end, or where the command's run ends, has arrived - no
        need to wait for the position to settle. (Live, the drive's resting
        status packet did not come again when it equalled the one before the
        run: the run looked going on for another POSITION_SETTLE_TIME.)"""
        return position <= 0 or position >= 100 or position == self.run_end

    @callback
    def _async_handle_bluetooth_event(self, service_info: BluetoothServiceInfoBleak, change: BluetoothChange) -> None:
        if (payload := service_info.manufacturer_data.get(MANUFACTURER_ID)) is not None:
            if len(payload) >= LONG_PACKET_MIN_LEN:
                self._long_packet = payload
            else:
                self._short_packet = payload
                self._short_packet_time = time.monotonic()
                self._changes_since_status = 0
            self._update_info(service_info.rssi)
            if len(payload) < LONG_PACKET_MIN_LEN and self.info is not None:
                self._follow_status(bool(self.info.in_action))
            self._schedule_recheck()
        super()._async_handle_bluetooth_event(service_info, change)

    def _follow_status(self, moving: bool) -> None:
        """A run starts: scan along. It ended: one more scan for the final position."""
        was_moving, self._status_moving = self._status_moving, moving
        if moving != was_moving:
            self.direction = Direction.NONE  # a new run (e.g. from the remote control) may go the other way
        if moving:
            self._status_moving_time = self._short_packet_time
        if moving and not was_moving:
            self.async_follow_run()
        elif was_moving and not moving:
            self.entry.async_create_background_task(
                self.hass, self.async_request_long_packet(), f"{self.address} final position scan"
            )

    def _schedule_recheck(self) -> None:
        """Bluetooth only calls back on *changed* advertisements, and a resting
        drive repeats the same long packet - so nothing would ever tell the
        entities that the door stopped. Re-evaluate at the next point where the
        status packet goes stale or the position counts as settled."""
        if self._cancel_recheck is not None:
            self._cancel_recheck()
            self._cancel_recheck = None
        now = time.monotonic()
        deadlines = [
            deadline
            for deadline in (
                self._short_packet_time + STATUS_PACKET_TTL if self._short_packet is not None else 0.0,
                self._position_time + POSITION_SETTLE_TIME if self._position is not None else 0.0,
                self._stop_acknowledged_time + STATUS_PACKET_TTL if self._stop_acknowledged_time else 0.0,
            )
            if deadline > now
        ]
        if deadlines:
            self._cancel_recheck = async_call_later(self.hass, min(deadlines) - now + 0.1, self._async_recheck)

    @callback
    def _async_recheck(self, _now: datetime) -> None:
        self._cancel_recheck = None
        self.async_update_listeners()
        self._schedule_recheck()

    @callback
    def _async_stop(self) -> None:
        if self._cancel_recheck is not None:
            self._cancel_recheck()
            self._cancel_recheck = None
        super()._async_stop()

    def _update_info(self, rssi: int) -> None:
        payloads = [p for p in (self._short_packet, self._long_packet) if p is not None]
        info = AdvertisementInfo.from_scan(self.address, rssi, payloads, product_class=self.product_class)
        self.info = info

        position = info.opening_progress_percent
        if position is not None and position != self._position:
            # The first position seen is no change: the door does not count as moving.
            if self._position is not None:
                now = time.monotonic()
                self._measure_speed(now, position)
                self.direction = Direction.OPENING if position > self._position else Direction.CLOSING
                if self._position == self.run_end:  # it leaves where that run ended: another run
                    self.run_end = None
                self._position_time = now
                self._changes.append(Sample(now, position))
                self._changes_since_status += 1
            self._position = position

        new_class = info.product_class is not None and info.product_class != self.product_class
        # The status packet alone brings the product, the serial follows with the long one.
        new_serial = info.serial_no is not None and str(info.serial_no) != self.entry.data.get(CONF_SERIAL_NO)
        if new_class or new_serial:
            self.product_class = info.product_class or self.product_class
            self._remember_product(info)

    def _measure_speed(self, now: float, position: float) -> None:
        """Over at least SPEED_MIN_INTERVAL: positions moments apart (several
        per second, some via two proxies) give no usable speed."""
        start = self._speed_from
        if start is None or now - self._position_time >= POSITION_SETTLE_TIME:  # a new run
            self._speed, self._speed_from = None, Sample(now, position)
            return
        elapsed = now - start.time
        if elapsed >= SPEED_MIN_INTERVAL:
            self._speed, self._speed_from = abs(position - start.position) / elapsed, Sample(now, position)

    def _remember_product(self, info: AdvertisementInfo) -> None:
        """Persist product data learned from the advertisement, so the long packet
        alone can be parsed after a restart, and fill in the device entry."""
        old = self.entry.data
        data = {
            **old,
            CONF_PRODUCT_CLASS: self.product_class,
            CONF_PRODUCT_ID: info.product_id if info.product_id is not None else old.get(CONF_PRODUCT_ID),
            CONF_PRODUCT_NAME: info.product_name or self.entry.data.get(CONF_PRODUCT_NAME),
            CONF_SERIAL_NO: str(info.serial_no) if info.serial_no is not None else self.entry.data.get(CONF_SERIAL_NO),
        }
        self.hass.config_entries.async_update_entry(self.entry, data=data)
        registry = dr.async_get(self.hass)
        if device := registry.async_get_device_by_identifier((DOMAIN, self.address), self.entry.entry_id):
            registry.async_update_device(
                device.id,
                model=data[CONF_PRODUCT_NAME],
                serial_number=data[CONF_SERIAL_NO],
            )
