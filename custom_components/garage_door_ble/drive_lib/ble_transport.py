"""bleak-based BleTransport implementation (Linux/BlueZ, macOS, Windows)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError

from .errors import DriveUnreachable
from .protocol import BC_RX, BC_TX
from .transport import BleTransport

# Connection interval 9-12 x 1.25 ms (11.25-15 ms), latency 0, supervision timeout
# 300 x 10 ms. The drive asks for an interval of 9-19 (its PPCP characteristic),
# ESPHome BT proxies connect with 6-9, i.e. partly below that range. Whether the
# drive insists on it is unproven: it keeps an idle link for 10 s either way.
CONNECTION_PARAMS = (9, 12, 0, 300)


class GattClient(Protocol):
    """What the transport uses of a bleak client: `BleakClient` and the clients of
    Home Assistant's Bluetooth stack (which subclass it) have it."""

    @property
    def is_connected(self) -> bool:
        """Whether the link is up."""

    @property
    def mtu_size(self) -> int:
        """The negotiated ATT MTU."""

    async def connect(self) -> None:
        """Connects to the drive."""

    async def disconnect(self) -> None:
        """Ends the link."""

    async def write_gatt_char(self, char_specifier: str, data: bytes, /, response: bool) -> None:
        """Writes to a characteristic."""

    async def start_notify(
        self, char_specifier: str, callback: Callable[[BleakGATTCharacteristic, bytearray], None], /
    ) -> None:
        """Subscribes to a characteristic's notifications."""

    async def stop_notify(self, char_specifier: str, /) -> None:
        """Ends the subscription."""


class BleakTransport(BleTransport):
    """bleak transport in one of two modes:

    - *address mode* (the CLI's case): pass an `address` and this class builds and
      owns the `BleakClient`, connecting it in `connect()` and disconnecting +
      dropping it in `disconnect()`.
    - *injected-client mode* (the Home Assistant integration's case): pass an
      existing `client` - e.g. one returned already-connected by
      `bleak_retry_connector.establish_connection()` using a BLEDevice from Home
      Assistant's shared Bluetooth stack. `connect()` then only connects it if it
      isn't already; the caller keeps ownership of the client object. This keeps
      `bleak-retry-connector`/`habluetooth` out of this core library - the HA glue
      lives in the HA integration and only hands us a ready client.
    """

    def __init__(
        self,
        address: str | None = None,
        adapter: str | None = None,
        on_log: Callable[[str], None] | None = None,
        *,
        client: GattClient | None = None,
        disconnect_reason: Callable[[], int | None] | None = None,
    ):
        if client is None and address is None:
            raise ValueError("BleakTransport needs either an address or an existing client")
        self._address = address
        self._adapter = adapter
        self._on_log = on_log or (lambda msg: None)
        self._client: GattClient | None = client
        self._owns_client = client is None
        # bleak has no API for the reason; whoever built the client may know it.
        self._disconnect_reason = disconnect_reason or (lambda: None)

    @classmethod
    def from_client(
        cls,
        client: GattClient,
        on_log: Callable[[str], None] | None = None,
        disconnect_reason: Callable[[], int | None] | None = None,
    ) -> BleakTransport:
        """Wrap an already-obtained (typically already-connected) BleakClient -
        the injected-client mode described in the class docstring."""
        return cls(client=client, on_log=on_log, disconnect_reason=disconnect_reason)

    def _on_disconnected(self, client: BleakClient) -> None:
        self._on_log(f"BLE connection lost (disconnected_callback), was connected={client.is_connected}")

    async def connect(self) -> None:
        if self._client is None:
            assert self._address is not None, "neither an address nor a client"
            self._client = BleakClient(
                self._address, adapter=self._adapter, disconnected_callback=self._on_disconnected
            )
        if not self._client.is_connected:
            try:
                await self._client.connect()
            except (BleakError, TimeoutError, OSError) as exc:
                raise DriveUnreachable(f"No connection to the drive: {exc or type(exc).__name__}") from exc
        self._on_log(f"MTU after connecting: {self._client.mtu_size}")
        await self._request_connection_params()

    async def _request_connection_params(self) -> None:
        """Best effort: only habluetooth's clients (Home Assistant, BT proxy) can
        do this. If it fails, the drive itself decides whether it stays."""
        request = getattr(self._client, "set_connection_params", None)
        if request is None:
            return
        try:
            await request(*CONNECTION_PARAMS)
        except Exception as exc:
            self._on_log(f"WARNING: connection parameters not set ({exc or type(exc).__name__})")

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._client.is_connected

    @property
    def disconnect_reason(self) -> int | None:
        return self._disconnect_reason()

    async def disconnect(self) -> None:
        if self._client is not None:
            await self._client.disconnect()
            # An injected client is owned by the caller (e.g. the HA connection
            # helper managing the connection-slot lifecycle) - disconnect it, but
            # keep the reference rather than dropping it.
            if self._owns_client:
                self._client = None

    async def write(self, data: bytes) -> None:
        assert self._client is not None, "not connected"
        self._on_log(f"  write_gatt_char {len(data)} bytes (is_connected={self._client.is_connected})")
        await self._client.write_gatt_char(BC_TX, data, response=False)

    async def start_notify(self, callback: Callable[[bytes], None]) -> None:
        assert self._client is not None, "not connected"

        def _on_notify(_: BleakGATTCharacteristic, data: bytearray) -> None:
            callback(bytes(data))

        await self._client.start_notify(BC_RX, _on_notify)

    async def stop_notify(self) -> None:
        if self._client is not None:
            await self._client.stop_notify(BC_RX)
