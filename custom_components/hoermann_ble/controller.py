"""Control plane: one short, signed GATT exchange per command.

A connection is never held: connect, wait for the challenge, send, leave. (The
drive itself drops an idle link after ~10 s.)
The per-drive lock keeps two button presses - or a button press and pairing -
from colliding on one drive: it takes only one connection.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.hass_dict import HassKey

from .const import CONTROL_TIMEOUT, DOMAIN, PAIRING_TIMEOUT
from .hoermann_lib import (
    Credentials,
    DriveDisconnected,
    DriveUnreachable,
    HoermannClient,
    HoermannError,
    NoAcknowledgement,
)
from .hoermann_lib.ble_transport import BleakTransport

_LOGGER = logging.getLogger(__name__)

_DRIVE_LOCKS: HassKey[dict[str, asyncio.Lock]] = HassKey(f"{DOMAIN}_drive_locks")


def _drive_lock(hass: HomeAssistant, address: str) -> asyncio.Lock:
    return hass.data.setdefault(_DRIVE_LOCKS, {}).setdefault(address, asyncio.Lock())


class DriveController:
    """Sends channel commands to one drive and reads its settings."""

    def __init__(self, hass: HomeAssistant, credentials: Credentials, name: str) -> None:
        self._hass = hass
        self._credentials = credentials
        self._name = name

    @property
    def address(self) -> str:
        return self._credentials.device_address

    async def async_send_channel(self, channel: int, still_wanted: Callable[[], bool] | None = None) -> bool:
        """Connecting takes seconds. `still_wanted` is asked right before the
        command goes out; if it says no, nothing is sent and False returned."""

        async def send(hoermann: HoermannClient) -> bool:
            if still_wanted is not None and not still_wanted():
                return False
            await hoermann.open_channel(self._credentials, channel=channel)
            # Writes are without response: give the stack a moment to flush the
            # last chunk before our own disconnect could cut it off. (The drive
            # usually drops the link itself within this time.)
            await asyncio.sleep(0.5)
            return True

        return await self._async_session(send)

    async def async_read_properties(self, menu_groups: list[int]) -> dict[int, int]:
        """{menu group (wire byte): value}, see hoermann_lib.menu_settings."""

        async def read(hoermann: HoermannClient) -> dict[int, int]:
            return await hoermann.read_properties(self._credentials, menu_groups)

        return await self._async_session(read)

    async def _async_session[T](self, exchange: Callable[[HoermannClient], Awaitable[T]]) -> T:
        """Connect, wait for the challenge, run `exchange`, leave."""
        try:
            return await _async_connected(self._hass, self.address, self._name, exchange)
        except DriveUnreachable as exc:
            if exc.__cause__ is None:  # no adapter or proxy can connect at all
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="no_connectable_path",
                    translation_placeholders={"address": self.address},
                ) from exc
            raise _command_failed(self.address, exc.__cause__) from exc.__cause__
        except HoermannError as exc:
            raise _command_failed(self.address, exc) from exc


async def async_register(
    hass: HomeAssistant, address: str, name: str, qr_text: str, *, pairing_window_open: bool | None
) -> Credentials:
    """Pairing over Home Assistant's Bluetooth: the drive's QR text in, the
    Tor-Schlüssel out. Raises the library's errors (QrFormatError,
    PairingWindowClosed, RegistrationRejected, NoAcknowledgement,
    DriveDisconnected, DriveUnreachable ...) so the config flow can name the cause."""

    async def register(hoermann: HoermannClient) -> Credentials:
        return await hoermann.register(qr_text, address, pairing_window_open=pairing_window_open)

    return await _async_connected(hass, address, name, register, within=PAIRING_TIMEOUT)


async def _async_connected[T](
    hass: HomeAssistant,
    address: str,
    name: str,
    exchange: Callable[[HoermannClient], Awaitable[T]],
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
    exchanging = False
    async with _drive_lock(hass, address):
        try:
            async with asyncio.timeout(within):
                try:
                    client = await establish_connection(BleakClientWithServiceCache, ble_device, name, max_attempts=3)
                except BleakError as exc:
                    raise DriveUnreachable(str(exc) or type(exc).__name__) from exc
                transport = BleakTransport.from_client(client, on_log=_LOGGER.debug)
                async with HoermannClient(transport, on_log=_LOGGER.debug) as hoermann:
                    await hoermann.wait_for_any_notification(timeout=10.0)
                    exchanging = True
                    return await exchange(hoermann)
        except BleakError as exc:
            if not exchanging:
                raise DriveUnreachable(str(exc) or type(exc).__name__) from exc
            raise DriveDisconnected("talking to the drive", outcome_unknown=True) from exc
        except TimeoutError as exc:
            if isinstance(exc, HoermannError):
                raise
            if not exchanging:
                raise DriveUnreachable("The drive did not answer in time.") from exc
            raise NoAcknowledgement("talking to the drive", outcome_unknown=True) from exc


def _command_failed(address: str, exc: BaseException) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="command_failed",
        translation_placeholders={"address": address, "error": str(exc) or type(exc).__name__},
    )
