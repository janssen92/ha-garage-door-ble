"""Tests for the bleak transport's two modes (address vs. injected client).

No real BLE: a FakeBleakClient records the calls. The injected-client mode is what
the Home Assistant integration uses - it hands in a client from
bleak_retry_connector.establish_connection() (already connected), so connect()
must not connect again and disconnect() must not drop the caller-owned client.
"""

from collections.abc import Callable
from unittest.mock import MagicMock

import pytest
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError

import custom_components.garage_door_ble.drive_lib.ble_transport as ble_transport_module
from custom_components.garage_door_ble.drive_lib.ble_transport import BleakTransport
from custom_components.garage_door_ble.drive_lib.errors import DriveUnreachable
from custom_components.garage_door_ble.drive_lib.protocol import BC_RX, BC_TX


class FakeBleakClient:
    def __init__(self, address: str = "AA:BB:CC:DD:EE:FF", *, connected: bool = False) -> None:
        self.address = address
        self.is_connected = connected
        self.mtu_size = 247
        self.connect_calls = 0
        self.disconnect_calls = 0
        self.written: list[tuple[str, bytes, bool]] = []
        self.notify_char: str | None = None
        self.stop_notify_char: str | None = None
        self._callback: Callable[[BleakGATTCharacteristic, bytearray], None] | None = None

    async def connect(self) -> None:
        self.connect_calls += 1
        self.is_connected = True

    async def disconnect(self) -> None:
        self.disconnect_calls += 1
        self.is_connected = False

    async def write_gatt_char(self, char: str, data: bytes, response: bool = True) -> None:
        self.written.append((char, bytes(data), response))

    async def start_notify(self, char: str, callback: Callable[[BleakGATTCharacteristic, bytearray], None]) -> None:
        self.notify_char = char
        self._callback = callback

    async def stop_notify(self, char: str) -> None:
        self.stop_notify_char = char


class FakeHaClient(FakeBleakClient):
    """Like the clients of Home Assistant's Bluetooth stack: they can request connection parameters."""

    def __init__(self, fail: bool = False) -> None:
        super().__init__(connected=True)
        self.requested: list[tuple[int, ...]] = []
        self._fail = fail

    async def set_connection_params(self, *params: int) -> None:
        if self._fail:
            raise NotImplementedError
        self.requested.append(params)


def test_requires_address_or_client() -> None:
    with pytest.raises(ValueError):
        BleakTransport()


async def test_address_mode_owns_and_drops_client(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[FakeBleakClient] = []

    def _factory(address: str, adapter: str | None = None, disconnected_callback: object = None) -> FakeBleakClient:
        client = FakeBleakClient(address)
        created.append(client)
        return client

    monkeypatch.setattr(ble_transport_module, "BleakClient", _factory)

    transport = BleakTransport("AA:BB:CC:DD:EE:FF")
    await transport.connect()
    assert created and created[0].connect_calls == 1

    await transport.write(b"\x01\x02")
    assert created[0].written == [(BC_TX, b"\x01\x02", False)]  # Write Without Response

    await transport.disconnect()
    assert created[0].disconnect_calls == 1
    # address mode drops its owned client so a fresh connect rebuilds one
    assert transport._client is None


async def test_injected_already_connected_client_not_reconnected() -> None:
    client = FakeBleakClient(connected=True)
    transport = BleakTransport.from_client(client)

    await transport.connect()
    assert client.connect_calls == 0  # establish_connection already connected it

    received: list[bytes] = []
    await transport.start_notify(received.append)
    assert client.notify_char == BC_RX

    await transport.disconnect()
    assert client.disconnect_calls == 1
    # injected client stays referenced - the caller owns its lifecycle
    assert transport._client is client


async def test_injected_disconnected_client_gets_connected() -> None:
    client = FakeBleakClient(connected=False)
    transport = BleakTransport(client=client)

    await transport.connect()
    assert client.connect_calls == 1


async def test_start_notify_wraps_bytearray() -> None:
    client = FakeBleakClient(connected=True)
    transport = BleakTransport(client=client)
    await transport.connect()

    received: list[bytes] = []
    await transport.start_notify(received.append)
    assert client._callback is not None
    client._callback(MagicMock(spec=BleakGATTCharacteristic), bytearray(b"\xaa\xbb"))
    assert received == [b"\xaa\xbb"]
    assert isinstance(received[0], bytes)


@pytest.mark.parametrize("error", [BleakError("not found"), TimeoutError()])
async def test_failed_connect_is_drive_unreachable(error: Exception, monkeypatch: pytest.MonkeyPatch) -> None:
    client = FakeBleakClient()

    async def _fail() -> None:
        raise error

    monkeypatch.setattr(client, "connect", _fail)
    with pytest.raises(DriveUnreachable):
        await BleakTransport.from_client(client).connect()


async def test_requests_connection_params_within_the_drives_range() -> None:
    client = FakeHaClient()
    await BleakTransport.from_client(client).connect()
    [(minimum, maximum, latency, _timeout)] = client.requested
    assert 9 <= minimum <= maximum <= 19
    assert latency <= 20


async def test_connection_params_are_best_effort() -> None:
    client = FakeHaClient(fail=True)
    lines: list[str] = []
    transport = BleakTransport.from_client(client, on_log=lines.append)
    await transport.connect()
    assert transport.is_connected
    assert any("connection parameters not set" in line for line in lines)


def test_disconnect_reason_comes_from_whoever_built_the_client() -> None:
    client = FakeBleakClient()
    assert BleakTransport.from_client(client).disconnect_reason is None
    assert BleakTransport(client=client, disconnect_reason=lambda: 0x3B).disconnect_reason == 0x3B
