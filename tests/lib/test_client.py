import asyncio
import base64
import os
import secrets
import struct
import time
from collections.abc import Callable, Coroutine

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from custom_components.garage_door_ble.drive_lib import protocol as p
from custom_components.garage_door_ble.drive_lib.client import DriveClient
from custom_components.garage_door_ble.drive_lib.credentials import Credentials
from custom_components.garage_door_ble.drive_lib.errors import (
    ChallengeMissing,
    DriveDisconnected,
    NoAcknowledgement,
    PropertiesRejected,
    RegistrationRejected,
)
from custom_components.garage_door_ble.drive_lib.transport import BleTransport

from .qr_texts import PREFIX_V2


class FakeTransport(BleTransport):
    """In-memory BleTransport - lets tests drive DriveClient without real BLE hardware.
    Mirrors the pattern validated live against a real Supramatic E4 (see the scratchpad
    scripts this was adapted from)."""

    def __init__(self) -> None:
        self._callback: Callable[[bytes], None] | None = None
        self.written: list[bytes] = []
        self._connected = False
        self._reason: int | None = None

    async def connect(self) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def disconnect_reason(self) -> int | None:
        return self._reason

    def drop(self, reason: int | None = None) -> None:
        """The drive closes the link."""
        self._connected = False
        self._reason = reason

    async def start_notify(self, callback: Callable[[bytes], None]) -> None:
        self._callback = callback

    async def stop_notify(self) -> None:
        pass

    async def write(self, data: bytes) -> None:
        if not self._connected:
            raise RuntimeError("stack-specific error: not connected")
        self.written.append(data)

    def notify(self, data: bytes) -> None:
        assert self._callback is not None, "not subscribed"
        self._callback(data)


def _challenge(client: DriveClient) -> bytes:
    """The challenge of the drive's last signed notification."""
    assert client._last_signed is not None
    return client._last_signed.challenge


def make_signed_notification_frame(challenge: bytes, notif_type: int, payload: bytes) -> bytes:
    body = challenge + struct.pack("<H", notif_type) + b"\x00\x00" + payload
    return bytes([p.ROUTING_SIGNED]) + struct.pack("<H", len(body) + 3) + body


def make_encrypted_ack_frame(status: int) -> bytes:
    return bytes([p.ROUTING_ENCRYPTED]) + struct.pack("<H", 1 + 3) + bytes([status])


def _make_qr_text() -> tuple[str, rsa.RSAPrivateKey]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    der = private_key.public_key().public_bytes(encoding=Encoding.DER, format=PublicFormat.SubjectPublicKeyInfo)
    return PREFIX_V2 + base64.b64encode(der).decode(), private_key


async def _enable(client: DriveClient, transport: FakeTransport) -> None:
    transport.notify(make_signed_notification_frame(os.urandom(8), p.NOTIF_ENABLED, b""))
    await client.wait_for_any_notification(timeout=2.0)


async def test_register_success(monkeypatch: pytest.MonkeyPatch) -> None:
    qr_text, _private_key = _make_qr_text()
    fixed_register_key = bytes(range(32))
    monkeypatch.setattr(secrets, "token_bytes", lambda n: fixed_register_key)

    transport = FakeTransport()
    async with DriveClient(transport) as client:
        await _enable(client, transport)

        device_wire_value = os.urandom(32)
        expected_root_key = p.xor_bytes(device_wire_value, fixed_register_key)

        async def responder() -> None:
            await asyncio.sleep(0.02)
            transport.notify(make_encrypted_ack_frame(p.ENCRYPTED_ACK_COMPLETE))
            await asyncio.sleep(0.02)
            chal = _challenge(client)
            rest = struct.pack("<H", 42) + device_wire_value
            transport.notify(make_signed_notification_frame(chal, p.NOTIF_ROOT_KEY, rest))

        asyncio.create_task(responder())
        creds = await client.register(qr_text, "AA:BB:CC:DD:EE:FF", timeout=2.0)

        assert creds.device_address == "AA:BB:CC:DD:EE:FF"
        assert creds.root_id == 42
        assert creds.root_key == expected_root_key
        assert creds.qr_prefix == PREFIX_V2


type Respond = Callable[[DriveClient, FakeTransport], Coroutine[None, None, None]]


async def _register(respond: Respond, *, answer_timeout: float = 2.0) -> Credentials:
    """Runs a registration against `respond(client, transport)`, which plays the drive."""
    qr_text, _private_key = _make_qr_text()
    transport = FakeTransport()
    async with DriveClient(transport) as client:
        await _enable(client, transport)
        drive = asyncio.create_task(respond(client, transport))
        try:
            return await client.register(qr_text, "AA:BB:CC:DD:EE:FF", timeout=answer_timeout)
        finally:
            await drive


async def test_register_rejected_by_the_drive() -> None:
    async def respond(client: DriveClient, transport: FakeTransport) -> None:
        await asyncio.sleep(0.02)
        transport.notify(make_encrypted_ack_frame(p.ENCRYPTED_ACK_ERROR))

    with pytest.raises(RegistrationRejected):
        await _register(respond)


async def test_register_without_root_key_but_link_up() -> None:
    async def respond(client: DriveClient, transport: FakeTransport) -> None:
        await asyncio.sleep(0.02)
        transport.notify(make_encrypted_ack_frame(p.ENCRYPTED_ACK_COMPLETE))

    with pytest.raises(NoAcknowledgement, match="may have carried out") as err:
        await _register(respond, answer_timeout=0.2)
    assert err.value.outcome_unknown


async def test_register_with_a_truncated_root_key_is_outcome_unknown() -> None:
    """The drive has registered us, but the key did not arrive in full: the user
    must learn that the outcome is unclear (Bluetooth reset), not get a crash."""

    async def respond(client: DriveClient, transport: FakeTransport) -> None:
        await asyncio.sleep(0.02)
        transport.notify(make_encrypted_ack_frame(p.ENCRYPTED_ACK_COMPLETE))
        await asyncio.sleep(0.02)
        chal = _challenge(client)
        transport.notify(make_signed_notification_frame(chal, p.NOTIF_ROOT_KEY, struct.pack("<H", 42) + bytes(20)))

    with pytest.raises(NoAcknowledgement, match="may have carried out") as err:
        await _register(respond, answer_timeout=0.2)
    assert err.value.outcome_unknown


async def test_garbled_notification_does_not_escape_the_callback() -> None:
    transport = FakeTransport()
    async with DriveClient(transport) as client:
        await _enable(client, transport)
        chal = _challenge(client)
        transport.notify(make_signed_notification_frame(chal, p.NOTIF_PROPERTIES_LIST, bytes([3, 5])))
        assert _challenge(client) == chal  # dropped, the last good one stays


async def test_nothing_is_sent_without_a_challenge() -> None:
    creds = Credentials(device_address="AA:BB:CC:DD:EE:FF", root_id=7, root_key=os.urandom(32))
    transport = FakeTransport()
    async with DriveClient(transport) as client:
        with pytest.raises(ChallengeMissing):
            await client.register(_make_qr_text()[0], "AA:BB:CC:DD:EE:FF")
        with pytest.raises(ChallengeMissing):
            await client.open_channel(creds)
    assert transport.written == []


async def test_register_drive_disconnects_before_the_acknowledgement() -> None:
    async def respond(client: DriveClient, transport: FakeTransport) -> None:
        await asyncio.sleep(0.02)
        transport.drop(0x3B)

    with pytest.raises(DriveDisconnected, match="0x3b: closed by the drive") as err:
        await _register(respond)
    assert err.value.reason == 0x3B
    assert not err.value.outcome_unknown


async def test_register_drive_disconnects_after_register_root() -> None:
    async def respond(client: DriveClient, transport: FakeTransport) -> None:
        await asyncio.sleep(0.02)
        transport.notify(make_encrypted_ack_frame(p.ENCRYPTED_ACK_COMPLETE))
        await asyncio.sleep(0.05)
        transport.drop()

    with pytest.raises(DriveDisconnected, match="may have carried out") as err:
        await _register(respond)
    assert err.value.reason is None
    assert err.value.outcome_unknown


async def test_register_keeps_a_root_key_followed_by_other_events() -> None:
    """The drive sends the root key once. Neither a notification right behind it
    nor the drive closing the link may make us lose it."""

    async def respond(client: DriveClient, transport: FakeTransport) -> None:
        await asyncio.sleep(0.02)
        transport.notify(make_encrypted_ack_frame(p.ENCRYPTED_ACK_COMPLETE))
        await asyncio.sleep(0.05)
        root = struct.pack("<H", 42) + os.urandom(32)
        transport.notify(make_signed_notification_frame(os.urandom(8), p.NOTIF_ROOT_KEY, root))
        transport.notify(make_signed_notification_frame(os.urandom(8), p.NOTIF_ENABLED, b""))
        transport.drop()

    assert (await _register(respond)).root_id == 42


async def test_register_waits_past_other_events_for_the_root_key() -> None:
    async def respond(client: DriveClient, transport: FakeTransport) -> None:
        await asyncio.sleep(0.02)
        transport.notify(make_encrypted_ack_frame(p.ENCRYPTED_ACK_COMPLETE))
        await asyncio.sleep(0.05)
        transport.notify(make_signed_notification_frame(os.urandom(8), p.NOTIF_ENABLED, b""))
        root = struct.pack("<H", 42) + os.urandom(32)
        transport.notify(make_signed_notification_frame(os.urandom(8), p.NOTIF_ROOT_KEY, root))

    assert (await _register(respond)).root_id == 42


async def test_register_does_not_log_the_qr_prefix() -> None:
    lines: list[str] = []
    transport = FakeTransport()
    async with DriveClient(transport, on_log=lines.append) as client:
        await _enable(client, transport)
        transport.drop()
        with pytest.raises(DriveDisconnected):
            await client.register(_make_qr_text()[0], "AA:BB:CC:DD:EE:FF")
    assert not any(PREFIX_V2[9:] in line for line in lines)


async def test_notification_contents_are_not_logged() -> None:
    lines: list[str] = []
    transport = FakeTransport()
    challenge, root = os.urandom(8), os.urandom(34)
    async with DriveClient(transport, on_log=lines.append):
        transport.notify(make_signed_notification_frame(challenge, p.NOTIF_ROOT_KEY, root))
        transport.notify(bytes([p.ROUTING_BLUECONTROL, 7, 0]) + root[:4])  # unknown io_id
    log = "\n".join(lines)
    assert "Signed notification" in log and "io_id=3" in log
    assert challenge.hex() not in log
    assert root.hex() not in log and root[:4].hex() not in log


async def test_write_on_a_dead_link_is_reported_as_disconnect() -> None:
    creds = Credentials(device_address="AA:BB:CC:DD:EE:FF", root_id=7, root_key=os.urandom(32))
    transport = FakeTransport()
    async with DriveClient(transport) as client:
        await _enable(client, transport)
        transport.drop(0x13)
        with pytest.raises(DriveDisconnected) as err:
            await client.open_channel(creds)
    assert err.value.reason == 0x13
    assert isinstance(err.value.__cause__, RuntimeError)


async def test_first_notification_missing() -> None:
    transport = FakeTransport()
    async with DriveClient(transport) as client:
        with pytest.raises(NoAcknowledgement):
            await client.wait_for_any_notification(timeout=0.05)
        transport.drop()
        with pytest.raises(DriveDisconnected):
            await client.wait_for_any_notification(timeout=5.0)


async def test_wait_for_disconnect() -> None:
    transport = FakeTransport()
    async with DriveClient(transport) as client:
        assert not await client.wait_for_disconnect(timeout=0.05)
        transport.drop()
        assert await client.wait_for_disconnect(timeout=0.05)


async def test_aborted_connect_closes_the_link(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = FakeTransport()

    async def _connect() -> None:
        transport._connected = True
        raise asyncio.CancelledError

    monkeypatch.setattr(transport, "connect", _connect)
    with pytest.raises(asyncio.CancelledError):
        async with DriveClient(transport):
            pass
    assert not transport.is_connected


async def test_failing_cleanup_does_not_hide_the_cause(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = FakeTransport()

    async def _fail() -> None:
        raise RuntimeError("stack hiccup")

    monkeypatch.setattr(transport, "disconnect", _fail)
    with pytest.raises(DriveDisconnected):
        async with DriveClient(transport):
            raise DriveDisconnected("testing", outcome_unknown=True)


async def test_failed_subscription_closes_the_link(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = FakeTransport()

    async def _fail(callback: Callable[[bytes], None]) -> None:
        raise RuntimeError("no such characteristic")

    monkeypatch.setattr(transport, "start_notify", _fail)
    with pytest.raises(RuntimeError):
        async with DriveClient(transport):
            pass
    assert not transport.is_connected


async def test_open_channel_sends_expected_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    fixed_now = 1700000000
    monkeypatch.setattr(time, "time", lambda: fixed_now)

    root_key = os.urandom(32)
    creds = Credentials(device_address="AA:BB:CC:DD:EE:FF", root_id=7, root_key=root_key)
    transport = FakeTransport()

    async with DriveClient(transport) as client:
        challenge = os.urandom(8)
        transport.notify(make_signed_notification_frame(challenge, p.NOTIF_ENABLED, b""))
        await client.wait_for_any_notification(timeout=2.0)

        assert not await client.open_channel(creds, channel=6, ack_timeout=0.05)  # no answer from a fake

        expected = p.build_switch_relais_frame(7, 6, root_key, challenge, now=fixed_now)
        assert b"".join(transport.written) == expected


async def test_open_channel_rejects_invalid_channel() -> None:
    transport = FakeTransport()
    creds = Credentials(device_address="AA:BB:CC:DD:EE:FF", root_id=7, root_key=os.urandom(32))
    async with DriveClient(transport) as client:
        await _enable(client, transport)
        with pytest.raises(ValueError):
            await client.open_channel(creds, channel=9)


async def test_read_properties_full_and_selected() -> None:
    creds = Credentials(device_address="AA:BB:CC:DD:EE:FF", root_id=7, root_key=os.urandom(32))
    transport = FakeTransport()

    async with DriveClient(transport) as client:
        await _enable(client, transport)

        async def responder_full() -> None:
            await asyncio.sleep(0.02)
            chal = _challenge(client)
            payload1 = (
                bytes([2])
                + bytes([1])
                + (0).to_bytes(2, "little", signed=True)
                + bytes([16])
                + (1).to_bytes(2, "little", signed=True)
            )
            transport.notify(make_signed_notification_frame(chal, p.NOTIF_PROPERTIES_LIST, payload1))
            payload2 = bytes([1]) + bytes([22]) + (5).to_bytes(2, "little", signed=True)
            transport.notify(make_signed_notification_frame(chal, p.NOTIF_PROPERTIES_LIST_END, payload2))

        asyncio.create_task(responder_full())
        result = await client.read_properties(creds, timeout=2.0)
        assert result == {1: 0, 16: 1, 22: 5}

        async def responder_selected() -> None:
            await asyncio.sleep(0.02)
            chal = _challenge(client)
            payload = (
                bytes([2])
                + bytes([1])
                + (3).to_bytes(2, "little", signed=True)
                + bytes([16])
                + (0).to_bytes(2, "little", signed=True)
            )
            transport.notify(make_signed_notification_frame(chal, p.NOTIF_PROPERTIES_LIST_END, payload))

        asyncio.create_task(responder_selected())
        result2 = await client.read_properties(creds, menu_groups=[1, 16], timeout=2.0)
        assert result2 == {1: 3, 16: 0}


async def test_write_properties_accepted() -> None:
    creds = Credentials(device_address="AA:BB:CC:DD:EE:FF", root_id=7, root_key=os.urandom(32))
    transport = FakeTransport()

    async with DriveClient(transport) as client:
        await _enable(client, transport)

        async def responder() -> None:
            await asyncio.sleep(0.02)
            chal = _challenge(client)
            transport.notify(make_signed_notification_frame(chal, p.NOTIF_PROPERTY_ACCEPTED, b""))

        asyncio.create_task(responder())
        await client.write_properties(creds, {16: 1}, timeout=2.0)  # must not raise


async def test_write_properties_rejected() -> None:
    creds = Credentials(device_address="AA:BB:CC:DD:EE:FF", root_id=7, root_key=os.urandom(32))
    transport = FakeTransport()

    async with DriveClient(transport) as client:
        await _enable(client, transport)

        async def responder() -> None:
            await asyncio.sleep(0.02)
            chal = _challenge(client)
            transport.notify(make_signed_notification_frame(chal, p.NOTIF_PROPERTIES_INVALID, b""))

        asyncio.create_task(responder())
        with pytest.raises(PropertiesRejected):
            await client.write_properties(creds, {16: 99}, timeout=2.0)


async def test_read_log() -> None:
    creds = Credentials(device_address="AA:BB:CC:DD:EE:FF", root_id=7, root_key=os.urandom(32))
    transport = FakeTransport()

    async with DriveClient(transport) as client:
        await _enable(client, transport)

        async def responder() -> None:
            await asyncio.sleep(0.02)
            chal = _challenge(client)
            # RELAIS entry (tag 2): causing_admin_id=1, user_id=0, otk_id=0, toggled_channel=1
            relais_data = (1).to_bytes(2, "little") + bytes([0]) + (0).to_bytes(2, "little") + bytes([1])
            ts = 12345
            payload1 = bytes([len(relais_data), 2]) + struct.pack("<I", ts) + relais_data
            transport.notify(make_signed_notification_frame(chal, p.NOTIF_LOG, payload1))

            # EXECUTED_ADMIN_ACTION entry (tag 6): causing_admin_id=1, action=CHANNEL_1 (0x11)
            action_data = (1).to_bytes(2, "little") + (0x11).to_bytes(2, "little")
            payload2 = bytes([len(action_data), 6]) + struct.pack("<I", ts + 10) + action_data
            transport.notify(make_signed_notification_frame(chal, p.NOTIF_LOG_END, payload2))

        asyncio.create_task(responder())
        entries = await client.read_log(creds, timeout=2.0)

        assert len(entries) == 2
        assert entries[0][0] == 2
        assert entries[1][0] == 6


async def test_read_service_data() -> None:
    creds = Credentials(device_address="AA:BB:CC:DD:EE:FF", root_id=7, root_key=os.urandom(32))
    transport = FakeTransport()

    async with DriveClient(transport) as client:
        await _enable(client, transport)

        async def responder() -> None:
            await asyncio.sleep(0.02)
            chal = _challenge(client)
            payload1 = bytes([2]) + struct.pack("<I", 1234) + bytes([1]) + struct.pack("<I", 99) + bytes([0])
            transport.notify(make_signed_notification_frame(chal, p.NOTIF_SERVICE_DATA, payload1))
            payload2 = bytes([1]) + struct.pack("<I", 5555) + bytes([7])
            transport.notify(make_signed_notification_frame(chal, p.NOTIF_SERVICE_DATA_END, payload2))

        asyncio.create_task(responder())
        result = await client.read_service_data(creds, timeout=2.0)
        assert result == {1: 1234, 0: 99, 7: 5555}


async def test_cancelled_while_disconnecting_finishes_the_disconnect(monkeypatch: pytest.MonkeyPatch) -> None:
    """A command cancels a background read; cut off in the middle of leaving, the
    link would stay up until the drive drops it, and the command would wait for it."""
    transport = FakeTransport()
    leaving = asyncio.Event()
    left = asyncio.Event()

    async def _slow_disconnect() -> None:
        leaving.set()
        await asyncio.sleep(0.05)
        transport._connected = False
        left.set()

    monkeypatch.setattr(transport, "disconnect", _slow_disconnect)

    async def read() -> None:
        async with DriveClient(transport):
            pass

    task = asyncio.create_task(read())
    await leaving.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert left.is_set()
    assert not transport.is_connected
