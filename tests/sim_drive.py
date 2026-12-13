"""Simulated drive behind the GATT client - the main test seam.

Plays the drive's side of the protocol as observed live on a SupraMatic 4
(docs/drive.md): its own RSA key (so the QR texts match), a fresh
challenge in every notification, registration (Encrypted-Ack, then the root key
on REGISTER_ROOT), HMAC check of every signed command and a record of the
channels it switched.

Two adapters connect a client to it:
- `SimDrive.transport()` - a BleTransport for DriveClient (lib and CLI tests),
- `SimDrive.bleak_client()` - the subset of a BleakClient that BleakTransport
  uses, for code that gets its client from `establish_connection` (controller).

Assumptions where the real drive was not observed are marked as such.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import os
import struct
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache

from bleak.exc import BleakError
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from lib.qr_texts import PREFIX_V2, PREFIX_V3

from custom_components.garage_door_ble.drive_lib import protocol as p
from custom_components.garage_door_ble.drive_lib.credentials import Credentials
from custom_components.garage_door_ble.drive_lib.transport import BleTransport

# Channels the SupraMatic 4 accepts; channel 6 makes it drop the link (verified live).
ACCEPTED_CHANNELS = frozenset(range(1, 6))
_READS = frozenset({p.READ_SERVICE_DATA_COMMAND_ID, p.GET_LOG_COMMAND_ID, p.GET_SELECTED_PROPERTIES_COMMAND_ID})
_COMMAND_CHANNEL = {command_id: channel for channel, command_id in p.CHANNEL_COMMAND_ID.items()}
# What the drive gives when it drops a request at random (live).
DROP_REASON = 0x3B
# HCI 0x13 "remote user terminated connection" - assumed, the live reason was not recorded.
REJECT_REASON = 0x13


@cache
def _private_key(slot: int) -> rsa.RSAPrivateKey:
    """One key per slot and test session - generating 2048-bit keys is slow."""
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def signed_notification(challenge: bytes, notif_type: int, payload: bytes = b"") -> bytes:
    body = challenge + struct.pack("<H", notif_type) + b"\x00\x00" + payload
    return bytes([p.ROUTING_SIGNED]) + struct.pack("<H", len(body) + 3) + body


def encrypted_ack(status: int) -> bytes:
    return bytes([p.ROUTING_ENCRYPTED]) + struct.pack("<H", 4) + bytes([status])


@dataclass
class SimDrive:
    """`pairing_window_open`: the window after pressing the Bluetooth button.
    `drop_after_chunks`: the drive closes the link after this many chunks of the
    next frame (the real one has a fixed time window per message).
    `key_slot`: drives with different slots have different RSA keys.
    `lose_root_key`: the drive registers, but the link drops before its answer.
    `swallow_commands`: this many channel commands are dropped like live - the
    link goes down with reason 0x3b right after, no gate state, nothing switched.
    `drop_reads`: this many reads (service data, log, settings) are cut off the
    same way."""

    key_slot: int = 0
    pairing_window_open: bool = True
    drop_after_chunks: int | None = None
    lose_root_key: bool = False
    swallow_commands: int = 0
    drop_reads: int = 0
    keys: dict[int, bytes] = field(default_factory=dict)
    received_channels: list[int] = field(default_factory=list)
    # Menu settings by wire byte (menu group), answered to GET_SELECTED_PROPERTIES.
    properties: dict[int, int] = field(default_factory=dict)
    # Service counters (type -> value) and log entries (tag, timestamp, data), newest first.
    service_data: dict[int, int] = field(default_factory=dict)
    log: list[tuple[int, int, bytes]] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    connections: int = 0
    _link: _Link | None = None

    # -- setup -------------------------------------------------------------

    def qr_text(self, version: int = 2) -> str:
        der = _private_key(self.key_slot).public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        return {2: PREFIX_V2, 3: PREFIX_V3}[version] + base64.b64encode(der).decode()

    def paired(self, address: str = "AA:BB:CC:DD:EE:FF") -> Credentials:
        """Credentials as if a registration had already happened."""
        root_id = self._new_root_id()
        self.keys[root_id] = os.urandom(p.SIZE_ROOT_KEY)
        return Credentials(device_address=address, root_id=root_id, root_key=self.keys[root_id])

    def forget(self) -> None:
        """Bluetooth reset at the drive: every key is gone."""
        self.keys.clear()

    def _new_root_id(self) -> int:
        return max(self.keys, default=0) + 1

    # -- adapters ----------------------------------------------------------

    def transport(self) -> SimTransport:
        return SimTransport(self)

    def bleak_client(self) -> SimBleakClient:
        return SimBleakClient(self)

    @property
    def is_connected(self) -> bool:
        return self._link is not None and self._link.up

    def drop(self, reason: int | None = None) -> None:
        """The drive closes the link."""
        if self._link is not None:
            self._link.up = False
            self._link.reason = reason

    # -- the drive's side --------------------------------------------------

    def _connect(self, notify: Callable[[bytes], None]) -> _Link:
        self.connections += 1
        self._link = _Link(notify)
        return self._link

    def _send(self, link: _Link, frame: bytes) -> None:
        """Notifications arrive asynchronously, like over the air."""

        def deliver() -> None:
            if link.up:
                link.notify(frame)

        asyncio.get_running_loop().call_soon(deliver)

    def _notify_signed(self, link: _Link, notif_type: int, payload: bytes = b"") -> None:
        link.challenge = os.urandom(8)
        self._send(link, signed_notification(link.challenge, notif_type, payload))

    def _subscribed(self, link: _Link) -> None:
        self._notify_signed(link, p.NOTIF_ENABLED)

    def _received(self, link: _Link, data: bytes) -> None:
        link.chunks += 1
        if self.drop_after_chunks is not None and link.chunks > self.drop_after_chunks:
            self.drop_after_chunks = None
            self.drop()
            return
        for io_id, payload in link.reassembler.feed(data):
            link.chunks = 0
            if io_id == p.ROUTING_ENCRYPTED:
                self._register_key(link, payload)
            elif io_id == p.ROUTING_SIGNED:
                self._signed_command(link, payload)

    def _register_key(self, link: _Link, ciphertext: bytes) -> None:
        if not self.pairing_window_open:
            # Live: the drive gives no answer at all outside the pairing window.
            self.rejected.append("pairing window closed")
            return
        try:
            register_key = _private_key(self.key_slot).decrypt(ciphertext, padding.PKCS1v15())
        except ValueError:
            register_key = b""
        # OpenSSL may answer a foreign ciphertext with random bytes instead of an error
        # (implicit rejection); then only the signature of REGISTER_ROOT gives it away.
        if len(register_key) != 32:
            # Assumed: the error status is documented, but was not seen live.
            self.rejected.append("register key not decryptable")
            self._send(link, encrypted_ack(p.ENCRYPTED_ACK_ERROR))
            return
        link.register_key = register_key
        self._send(link, encrypted_ack(p.ENCRYPTED_ACK_COMPLETE))

    def _signed_command(self, link: _Link, payload: bytes) -> None:
        message, signature = payload[: -p.SIZE_SIGNATURE], payload[-p.SIZE_SIGNATURE :]
        root_id, command_id, length = struct.unpack_from("<HHH", message)
        key = link.register_key if command_id == p.REGISTER_ROOT_COMMAND_ID else self.keys.get(root_id)
        if length != len(payload) or key is None or link.challenge is None:
            self._reject(f"unknown command or key (root_id={root_id}, command={command_id:#06x})")
            return
        expected = hmac.new(key, message + link.challenge, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            # Assumed: what the real drive does on a wrong signature was not observed.
            self._reject("wrong signature")
            return
        if command_id == p.REGISTER_ROOT_COMMAND_ID:
            new_id = self._new_root_id()
            self.keys[new_id] = os.urandom(p.SIZE_ROOT_KEY)
            wire = p.xor_bytes(self.keys[new_id], key)
            link.register_key = None
            if self.lose_root_key:
                self.drop()
                return
            self._notify_signed(link, p.NOTIF_ROOT_KEY, struct.pack("<H", new_id) + wire)
        elif (channel := _COMMAND_CHANNEL.get(command_id)) is not None and self.swallow_commands:
            self.swallow_commands -= 1
            self.drop(DROP_REASON)
        elif command_id in _READS and self.drop_reads:
            self.drop_reads -= 1
            self.drop(DROP_REASON)
        elif (channel := _COMMAND_CHANNEL.get(command_id)) is not None:
            self.received_channels.append(channel)
            if channel not in ACCEPTED_CHANNELS:
                self._reject(f"channel {channel} not available")
                return
            # Live: a gate-state notification follows, the link stays up.
            self._notify_signed(link, p.NOTIF_GATE_STATE, bytes(16))
        elif command_id == p.GET_SELECTED_PROPERTIES_COMMAND_ID:
            groups = [group for group in message[6:] if group != 0xFF and group in self.properties]
            answer = bytes([len(groups)]) + b"".join(struct.pack("<Bh", g, self.properties[g]) for g in groups)
            self._notify_signed(link, p.NOTIF_PROPERTIES_LIST_END, answer)
        elif command_id == p.READ_SERVICE_DATA_COMMAND_ID:
            items = list(self.service_data.items())
            answer = bytes([len(items)]) + b"".join(struct.pack("<IB", value, kind) for kind, value in items)
            self._notify_signed(link, p.NOTIF_SERVICE_DATA_END, answer)
        elif command_id == p.GET_LOG_COMMAND_ID:
            for tag, timestamp, data in self.log:
                self._notify_signed(link, p.NOTIF_LOG, bytes([len(data), tag]) + struct.pack("<I", timestamp) + data)
            self._notify_signed(link, p.NOTIF_LOG_END)
        else:
            self._reject(f"command {command_id:#06x} not simulated")

    def _reject(self, why: str) -> None:
        self.rejected.append(why)
        self.drop(REJECT_REASON)


@dataclass
class _Link:
    """One GATT connection as the drive sees it."""

    notify: Callable[[bytes], None]
    up: bool = True
    reason: int | None = None
    challenge: bytes | None = None
    register_key: bytes | None = None
    chunks: int = 0
    reassembler: p.NotificationReassembler = field(default_factory=p.NotificationReassembler)


class SimTransport(BleTransport):
    def __init__(self, drive: SimDrive) -> None:
        self._drive = drive
        self._link: _Link | None = None
        self._callback: Callable[[bytes], None] | None = None

    async def connect(self) -> None:
        self._link = self._drive._connect(lambda data: self._callback and self._callback(data))

    async def disconnect(self) -> None:
        if self._link is not None:
            self._link.up = False

    async def write(self, data: bytes) -> None:
        assert len(data) <= p.GATT_WRITE_CHUNK_SIZE
        if self._link is None or not self._link.up:
            raise RuntimeError("stack-specific error: not connected")
        self._drive._received(self._link, data)

    async def start_notify(self, callback: Callable[[bytes], None]) -> None:
        self._callback = callback
        assert self._link is not None, "not connected"
        self._drive._subscribed(self._link)

    async def stop_notify(self) -> None:
        self._callback = None

    @property
    def is_connected(self) -> bool:
        return self._link is not None and self._link.up

    @property
    def disconnect_reason(self) -> int | None:
        return None if self._link is None else self._link.reason


class SimBleakClient:
    """What BleakTransport.from_client needs of a connected BleakClient."""

    mtu_size = 23

    def __init__(self, drive: SimDrive) -> None:
        self._drive = drive
        self._callback: Callable[[object, bytearray], None] | None = None
        self._link = drive._connect(lambda data: self._callback and self._callback(None, bytearray(data)))

    @property
    def is_connected(self) -> bool:
        return self._link.up

    async def write_gatt_char(self, char: str, data: bytes, response: bool = False) -> None:
        assert char == p.BC_TX
        assert response is False
        assert len(data) <= p.GATT_WRITE_CHUNK_SIZE
        if not self._link.up:
            raise BleakError("not connected")
        self._drive._received(self._link, bytes(data))

    async def start_notify(self, char: str, callback: Callable[[object, bytearray], None]) -> None:
        assert char == p.BC_RX
        self._callback = callback
        assert self._link is not None, "not connected"
        self._drive._subscribed(self._link)

    async def stop_notify(self, char: str) -> None:
        self._callback = None

    async def disconnect(self) -> None:
        self._link.up = False
