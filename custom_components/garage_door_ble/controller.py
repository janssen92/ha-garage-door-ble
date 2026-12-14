"""Control plane: one short, signed GATT exchange per command.

A connection is never held: connect, wait for the challenge, send, leave. (The
drive itself drops an idle link after ~10 s, and it does not advertise while
connected - a held link would hide the positions of a run.)
The per-drive lock keeps two button presses - or a button press and pairing -
from colliding on one drive: it takes only one connection. Reads in the
background (operating data, settings) give way: a command cancels them, and
they do not start while a command's run may be starting.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import statistics
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.hass_dict import HassKey

from .const import (
    BACKGROUND_AFTER_COMMAND,
    BACKGROUND_TIMEOUT,
    COMMAND_LATENCY_SAMPLES,
    CONTROL_TIMEOUT,
    DOMAIN,
    PAIRING_TIMEOUT,
    READ_ATTEMPTS,
)
from .drive_lib import (
    Credentials,
    DriveClient,
    DriveDisconnected,
    DriveError,
    DriveUnreachable,
    NoAcknowledgement,
)
from .drive_lib.ble_transport import BleakTransport

_LOGGER = logging.getLogger(__name__)


@dataclass
class _Link:
    """Who talks to one drive: one at a time, and which read may be cancelled."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    background: asyncio.Task[Any] | None = None
    last_command: float = 0.0  # time.monotonic() when the last command (or pairing) ended


_LINKS: HassKey[dict[str, _Link]] = HassKey(f"{DOMAIN}_links")


def _link(hass: HomeAssistant, address: str) -> _Link:
    return hass.data.setdefault(_LINKS, {}).setdefault(address, _Link())


class DriveBusy(HomeAssistantError):
    """A background read gave way to a command (or found the drive busy)."""


class Sent(StrEnum):
    """What became of a channel command."""

    NOT_SENT = "not_sent"  # `still_wanted` said no
    ACKNOWLEDGED = "acknowledged"  # the drive answered with its gate state
    # Out, but the drive did not answer. Seen live: then it had dropped the
    # command, the door stood. Whether to send it again is the caller's call.
    UNACKNOWLEDGED = "unacknowledged"


class DriveController:
    """Sends channel commands to one drive and reads its settings."""

    def __init__(self, hass: HomeAssistant, credentials: Credentials, name: str) -> None:
        self._hass = hass
        self._credentials = credentials
        self._name = name
        self._latencies: deque[float] = deque(maxlen=COMMAND_LATENCY_SAMPLES)

    @property
    def address(self) -> str:
        return self._credentials.device_address

    @property
    def command_latency(self) -> float | None:
        """Seconds from asking for a command to the drive acknowledging it
        (connecting is most of it): the median of the last acknowledged
        commands, None before the first."""
        return statistics.median(self._latencies) if self._latencies else None

    async def async_send_channel(self, channel: int, still_wanted: Callable[[], bool] | None = None) -> Sent:
        """Connecting takes up to seconds. `still_wanted` is asked right before
        the command goes out; if it says no, nothing is sent."""
        asked = time.monotonic()

        async def send(drive: DriveClient) -> Sent:
            if still_wanted is not None and not still_wanted():
                return Sent.NOT_SENT
            # The answer proves the drive has the whole frame: no wait for a flush.
            if not await drive.open_channel(self._credentials, channel=channel):
                _LOGGER.debug("%s: channel %s was not acknowledged", self.address, channel)
                return Sent.UNACKNOWLEDGED
            self._latencies.append(time.monotonic() - asked)
            return Sent.ACKNOWLEDGED

        return await self._async_session(send)

    async def async_read_properties(self, menu_groups: list[int]) -> dict[int, int]:
        """{menu group (wire byte): value}, see drive_lib.menu_settings.
        In the background: raises DriveBusy if a command comes first."""

        async def read(drive: DriveClient) -> dict[int, int]:
            return await drive.read_properties(self._credentials, menu_groups)

        return await self._async_session(read, background=True)

    async def async_read_operating_data(self) -> tuple[dict[int, int], list[tuple[int, int, bytes]] | None]:
        """Service counters and the drive's log (drive_lib.device_log), in one
        connection; the log is None if only it failed (it grows with every run).
        In the background: raises DriveBusy if a command comes first."""

        async def read(drive: DriveClient) -> tuple[dict[int, int], list[tuple[int, int, bytes]] | None]:
            service = await drive.read_service_data(self._credentials)
            try:
                log = await drive.read_log(self._credentials)
            except DriveError as exc:
                _LOGGER.debug("%s: reading the log failed: %s", self.address, exc)
                log = None
            return service, log

        return await self._async_session(read, background=True)

    async def _async_session[T](
        self, exchange: Callable[[DriveClient], Awaitable[T]], *, background: bool = False
    ) -> T:
        """Connect, wait for the challenge, run `exchange`, leave."""
        connected = _async_in_background if background else _async_connected
        try:
            return await connected(self._hass, self.address, self._name, exchange)
        except DriveUnreachable as exc:
            if exc.__cause__ is None:  # no adapter or proxy can connect at all
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="no_connectable_path",
                    translation_placeholders={"address": self.address},
                ) from exc
            raise _command_failed(self.address, exc.__cause__) from exc.__cause__
        except DriveError as exc:
            raise _command_failed(self.address, exc) from exc


async def async_register(hass: HomeAssistant, address: str, name: str, qr_text: str) -> Credentials:
    """Pairing over Home Assistant's Bluetooth: the drive's QR text in, the
    Tor-Schlüssel out. Raises the library's errors (QrFormatError,
    RegistrationRejected, NoAcknowledgement,
    DriveDisconnected, DriveUnreachable ...) so the config flow can name the cause."""

    async def register(drive: DriveClient) -> Credentials:
        return await drive.register(qr_text, address)

    return await _async_connected(hass, address, name, register, within=PAIRING_TIMEOUT)


async def _async_connected[T](
    hass: HomeAssistant,
    address: str,
    name: str,
    exchange: Callable[[DriveClient], Awaitable[T]],
    *,
    within: float = CONTROL_TIMEOUT,
) -> T:
    """Connect, wait for the challenge, run `exchange`, leave - one connection
    per drive at a time. Until `exchange` starts nothing was sent: problems are
    DriveUnreachable (with the cause, if there is one). Once it has started, the
    drive may have acted on it: a lost link or the time running out are
    DriveDisconnected / NoAcknowledgement with `outcome_unknown`."""
    ble_device = bluetooth.async_ble_device_from_address(hass, address, connectable=True)
    if ble_device is None:
        raise DriveUnreachable(f"No Bluetooth adapter or proxy that can connect to {address} is in range.")
    link = _link(hass, address)
    in_background = link.background is not None and link.background is asyncio.current_task()
    if link.background is not None and not in_background:
        link.background.cancel()  # commands and pairing come first
    async with link.lock:
        try:
            return await _async_exchange(ble_device, name, exchange, within)
        finally:
            if not in_background:
                link.last_command = time.monotonic()


async def _async_exchange[T](
    ble_device: BLEDevice, name: str, exchange: Callable[[DriveClient], Awaitable[T]], within: float
) -> T:
    exchanging = False
    try:
        async with asyncio.timeout(within):
            try:
                client = await establish_connection(BleakClientWithServiceCache, ble_device, name, max_attempts=3)
            except BleakError as exc:
                raise DriveUnreachable(str(exc) or type(exc).__name__) from exc
            log = functools.partial(_LOGGER.debug, "%s: %s", name)
            transport = BleakTransport.from_client(client, on_log=log)
            async with DriveClient(transport, on_log=log) as drive:
                await drive.wait_for_any_notification(timeout=10.0)
                exchanging = True
                return await exchange(drive)
    except BleakError as exc:
        if not exchanging:
            raise DriveUnreachable(str(exc) or type(exc).__name__) from exc
        raise DriveDisconnected("talking to the drive", outcome_unknown=True) from exc
    except TimeoutError as exc:
        if isinstance(exc, DriveError):
            raise
        if not exchanging:
            raise DriveUnreachable("The drive did not answer in time.") from exc
        raise NoAcknowledgement("talking to the drive", outcome_unknown=True) from exc


async def _async_read_retrying[T](
    hass: HomeAssistant, address: str, name: str, exchange: Callable[[DriveClient], Awaitable[T]]
) -> T:
    """Reads change nothing on the drive, so a dropped link is simply tried again
    (live, the drive drops a request now and then, the next one goes through)."""
    for attempt in range(1, READ_ATTEMPTS + 1):
        try:
            return await _async_connected(hass, address, name, exchange, within=BACKGROUND_TIMEOUT)
        except DriveDisconnected as exc:
            if attempt == READ_ATTEMPTS:
                raise
            _LOGGER.debug("%s: read attempt %s failed, trying again: %s", address, attempt, exc)
    raise AssertionError("unreachable")  # pragma: no cover


async def _async_in_background[T](
    hass: HomeAssistant, address: str, name: str, exchange: Callable[[DriveClient], Awaitable[T]]
) -> T:
    """Like `_async_connected`, but any command cancels it (DriveBusy) - and it
    does not even start while someone else talks to the drive, or shortly after
    a command: while connected the drive does not advertise, so the positions
    of a starting run would not come."""
    link = _link(hass, address)
    recent_command = time.monotonic() - link.last_command < BACKGROUND_AFTER_COMMAND
    if link.lock.locked() or link.background is not None or (link.last_command and recent_command):
        raise DriveBusy(translation_domain=DOMAIN, translation_key="drive_busy")
    task = asyncio.ensure_future(_async_read_retrying(hass, address, name, exchange))
    link.background = task
    try:
        await asyncio.wait([task])  # unlike `await task`, a cancelled task does not raise here
    finally:
        if not task.done():  # we were cancelled ourselves: so is the exchange
            task.cancel()
            await asyncio.wait([task])
        link.background = None
    if task.cancelled():  # pushed aside by a command
        raise DriveBusy(translation_domain=DOMAIN, translation_key="drive_busy")
    return task.result()


def _command_failed(address: str, exc: BaseException) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="command_failed",
        translation_placeholders={"address": address, "error": str(exc) or type(exc).__name__},
    )
