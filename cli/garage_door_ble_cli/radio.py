"""Where the CLI's Bluetooth comes from: the local adapter or an ESPHome BT proxy.

A radio offers the same two things either way: a scanner (for scan_devices) and
a transport to one drive.
"""

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, Protocol

from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError

from drive_lib import DriveUnreachable
from drive_lib.ble_transport import BleakTransport
from drive_lib.transport import BleTransport

if TYPE_CHECKING:
    from habluetooth import BluetoothManager, BluetoothServiceInfoBleak

ENV_VAR_PROXY_HOST = "GARAGE_PROXY_HOST"
ENV_VAR_PROXY_KEY = "GARAGE_PROXY_KEY"

_PROXY_CONNECT_TIMEOUT = 30.0
_DRIVE_SEEN_TIMEOUT = 30.0


class ProxyError(Exception):
    """The BT proxy itself is the problem, not a drive."""


class Radio(Protocol):
    @property
    def scanner_factory(self) -> Callable[..., Any]:
        """Builds a scanner like BleakScanner(detection_callback=..., adapter=...)."""

    async def transport(self, address: str) -> BleTransport:
        """A not yet connected transport to the drive at `address`."""


class LocalRadio:
    scanner_factory = BleakScanner

    def __init__(self, adapter: str | None, on_log: Callable[[str], None]) -> None:
        self._adapter = adapter
        self._on_log = on_log

    async def transport(self, address: str) -> BleakTransport:
        return BleakTransport(address, adapter=self._adapter, on_log=self._on_log)


class ProxyRadio:
    def __init__(
        self, manager: BluetoothManager, disconnect_reasons: dict[int, int], on_log: Callable[[str], None]
    ) -> None:
        from habluetooth.wrappers import HaBleakScannerWrapper

        self.scanner_factory = HaBleakScannerWrapper
        self._manager = manager
        self._disconnect_reasons = disconnect_reasons
        self._on_log = on_log

    async def transport(self, address: str) -> BleakTransport:
        from bleak_retry_connector import establish_connection
        from habluetooth.wrappers import HaBleakClientWrapper

        address = address.upper()
        device = await self._wait_until_seen(address)
        try:
            # Retrying is safe: nothing has been sent to the drive yet.
            client = await establish_connection(
                HaBleakClientWrapper,
                device,
                address,
                disconnected_callback=lambda _: self._on_log("BLE connection lost"),
                max_attempts=3,
            )
        except (BleakError, TimeoutError) as exc:
            raise DriveUnreachable(f"No connection to the drive via the BT proxy: {exc or type(exc).__name__}") from exc
        key = int(address.replace(":", ""), 16)
        return BleakTransport.from_client(
            client, on_log=self._on_log, disconnect_reason=lambda: self._disconnect_reasons.get(key)
        )

    async def _wait_until_seen(self, address: str) -> BLEDevice:
        deadline = asyncio.get_running_loop().time() + _DRIVE_SEEN_TIMEOUT
        while (device := self._manager.async_ble_device_from_address(address, True)) is None:
            if asyncio.get_running_loop().time() >= deadline:
                raise DriveUnreachable(
                    f"The BT proxy hasn't seen {address} within {_DRIVE_SEEN_TIMEOUT:.0f}s - out of range?"
                )
            await asyncio.sleep(0.2)
        return device


@asynccontextmanager
async def _proxy_radio(host: str, key: str, on_log: Callable[[str], None]) -> AsyncIterator[ProxyRadio]:
    # Imported here: the local adapter must work without these packages.
    try:
        import bleak_esphome
        import habluetooth
        from aioesphomeapi.client import APIClient
        from aioesphomeapi.core import APIConnectionError
    except ImportError as exc:
        raise ProxyError(f"The BT proxy needs the package bleak-esphome ({exc}).") from exc

    disconnect_reasons: dict[int, int] = {}

    class ReasonRecordingClient(APIClient):
        """bleak-esphome only logs the reason code of a disconnect, we want to report it."""

        async def bluetooth_device_connect(
            self,
            address: int,
            on_bluetooth_connection_state: Callable[[bool, int, int], None],
            *args: Any,
            **kwargs: Any,
        ) -> Callable[[], None]:
            disconnect_reasons.pop(address, None)

            def on_state(connected: bool, mtu: int, error: int) -> None:
                if not connected and error:
                    disconnect_reasons[address] = error
                on_bluetooth_connection_state(connected, mtu, error)

            return await super().bluetooth_device_connect(address, on_state, *args, **kwargs)

    class Manager(habluetooth.BluetoothManager):
        def _discover_service_info(self, service_info: BluetoothServiceInfoBleak) -> None:
            """Home Assistant's discovery hook, nothing to do here."""

    manager = Manager()
    habluetooth.set_manager(manager)
    await manager.async_setup()

    client = ReasonRecordingClient(address=host, port=6053, password=None, noise_psk=key)
    try:
        try:
            async with asyncio.timeout(_PROXY_CONNECT_TIMEOUT):
                await client.connect(login=True)
                device_info = await client.device_info()
        except (APIConnectionError, TimeoutError, OSError) as exc:
            raise ProxyError(f"BT proxy {host} not reachable: {exc or type(exc).__name__}") from exc

        data = bleak_esphome.connect_scanner(client, device_info, True)
        assert data.scanner is not None, "the proxy has no Bluetooth"
        stop_scanner = data.scanner.async_setup()
        unregister_scanner = manager.async_register_scanner(data.scanner)

        def proxy_gone(*_: object) -> None:
            """Without this the links through the proxy would still count as up."""
            data.bluetooth_device.async_set_unavailable()
            for callback in list(data.disconnect_callbacks):
                callback()

        def on_connection_closed(*_: object) -> None:
            on_log("WARNING: the connection to the BT proxy itself was lost")
            proxy_gone()

        remove_closed_callback = client.add_connection_closed_callback(on_connection_closed)
        on_log(f"Connected to BT proxy {device_info.name}")
        try:
            yield ProxyRadio(manager, disconnect_reasons, on_log)
        finally:
            remove_closed_callback()
            proxy_gone()
            unregister_scanner()
            stop_scanner()
    finally:
        await client.disconnect()
        manager.async_stop()


@asynccontextmanager
async def open_radio(proxy: str | None, adapter: str | None, on_log: Callable[[str], None]) -> AsyncIterator[Radio]:
    """The BT proxy if one is given (argument or environment), else the local adapter."""
    host = proxy or os.environ.get(ENV_VAR_PROXY_HOST)
    if not host or adapter:
        yield LocalRadio(adapter, on_log)
        return
    key = os.environ.get(ENV_VAR_PROXY_KEY)
    if not key:
        raise ProxyError(f"The BT proxy's API key is missing: set ${ENV_VAR_PROXY_KEY}.")
    async with _proxy_radio(host, key, on_log) as radio:
        yield radio
