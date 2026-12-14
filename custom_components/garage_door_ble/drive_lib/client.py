"""
High-level client: connects the transport (BleTransport) to the pure
protocol logic (protocol.py) and the RSA crypto (crypto_rsa.py).

Everything a new caller (Home Assistant integration, custom script,
fingerprint-reader bridge, ...) needs is this class plus a Credentials
instance - no BLE or crypto details required.
"""

from __future__ import annotations

import asyncio
import contextlib
import secrets
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from typing import Any

from .credentials import Credentials
from .crypto_rsa import load_device_public_key, rsa_pkcs1v15_encrypt
from .errors import (
    ChallengeMissing,
    DriveDisconnected,
    NoAcknowledgement,
    PropertiesRejected,
    RegistrationRejected,
)
from .protocol import (
    ENCRYPTED_ACK_COMPLETE,
    ENCRYPTED_ACK_ERROR,
    NOTIF_GATE_STATE,
    NOTIF_LOG_END,
    NOTIF_PROPERTIES_INVALID,
    NOTIF_PROPERTIES_LIST_END,
    NOTIF_PROPERTY_ACCEPTED,
    NOTIF_ROOT_KEY,
    NOTIF_SERVICE_DATA_END,
    ROUTING_ENCRYPTED,
    ROUTING_SIGNED,
    NotificationReassembler,
    ParsedSignedNotification,
    QrText,
    batch_menu_groups_for_selected_properties,
    build_get_log_frame,
    build_get_properties_frame,
    build_get_selected_properties_frame,
    build_read_service_data_frame,
    build_register_root_frame,
    build_registration_frame,
    build_set_properties_frame,
    build_switch_relais_frame,
    chunk,
    derive_root_key,
)
from .transport import BleTransport

# How often a wait checks whether the link is still up.
_LINK_POLL_INTERVAL = 0.1
# How long the drive may take to acknowledge the RSA-encrypted registration key.
ENCRYPTED_ACK_TIMEOUT = 20.0
# How long the drive may take to answer a channel command with its gate state
# (seen live: ~0.25 s, then it closes the link itself).
CHANNEL_ACK_TIMEOUT = 2.0


async def _finish(cleanup: Coroutine[Any, Any, None]) -> None:
    """Runs `cleanup` to its end even if we are cancelled meanwhile (a command
    pushing a background read aside), and only then passes the cancellation on.
    Cut off halfway, the link would stay up until the drive drops it (~10 s) -
    and the command that cancelled us would meet a drive still busy with it."""
    task = asyncio.ensure_future(cleanup)
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():  # further cancellations wait for the cleanup too
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(task)
        raise


class DriveClient:
    def __init__(self, transport: BleTransport, on_log: Callable[[str], None] | None = None):
        self._transport = transport
        self._on_log = on_log or (lambda msg: None)
        self._reassembler = NotificationReassembler()
        self._last_signed: ParsedSignedNotification | None = None
        self._last_encrypted_ack: int | None = None
        self._signed_event = asyncio.Event()
        self._encrypted_event = asyncio.Event()
        self._extra_signed_queues: list[asyncio.Queue[ParsedSignedNotification]] = []

    async def __aenter__(self) -> DriveClient:
        try:
            await self._transport.connect()
            async with self._link("subscribing to notifications"):
                await self._transport.start_notify(self._on_notify)
        except BaseException:
            # __aexit__ doesn't run if we fail here - don't leave the link open.
            await _finish(self._disconnect())
            raise
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await _finish(self._close())

    async def _close(self) -> None:
        try:
            await self._transport.stop_notify()
        except Exception as exc:
            self._on_log(f"WARNING: stop_notify failed during cleanup ({exc}), the connection was likely already gone")
        await self._disconnect()

    async def _disconnect(self) -> None:
        """A failing cleanup must hide neither the result nor the actual error."""
        try:
            await self._transport.disconnect()
        except Exception as exc:
            self._on_log(f"WARNING: disconnecting failed ({exc or type(exc).__name__})")

    def _on_notify(self, data: bytes) -> None:
        # Types and lengths only: the contents include challenges and the root key.
        self._on_log(f"RAW notification ({len(data)} bytes)")
        for io_id, payload in self._reassembler.feed(data):
            if io_id == ROUTING_SIGNED:
                try:
                    notif = ParsedSignedNotification.parse(payload)
                except ValueError as exc:
                    self._on_log(f"WARNING: {exc}")
                    continue
                self._on_log(f"Signed notification type={notif.notif_type} ({len(notif.payload)} bytes payload)")
                self._last_signed = notif
                self._signed_event.set()
                for queue in self._extra_signed_queues:
                    queue.put_nowait(notif)
            elif io_id == ROUTING_ENCRYPTED:
                status = payload[0] if payload else None
                self._on_log(f"Encrypted acknowledgement status={status}")
                self._last_encrypted_ack = status
                self._encrypted_event.set()
            else:
                self._on_log(f"Notification with unhandled io_id={io_id} ({len(payload)} bytes)")

    @asynccontextmanager
    async def _link(self, phase: str, *, outcome_unknown: bool = False) -> AsyncIterator[None]:
        """Turns whatever the Bluetooth stack raises on a dead link into DriveDisconnected."""
        try:
            yield
        except Exception as exc:
            if isinstance(exc, DriveDisconnected) or self._transport.is_connected:
                raise
            raise self._disconnected(phase, outcome_unknown) from exc

    def _disconnected(self, phase: str, outcome_unknown: bool) -> DriveDisconnected:
        return DriveDisconnected(phase, self._transport.disconnect_reason, outcome_unknown=outcome_unknown)

    async def _wait[T](
        self, answer: Coroutine[Any, Any, T], timeout: float, phase: str, *, outcome_unknown: bool = False
    ) -> T:
        """Waits for `answer`, but not longer than the link lives. Raises
        NoAcknowledgement (link up, no answer) or DriveDisconnected."""
        task = asyncio.ensure_future(answer)
        deadline = asyncio.get_running_loop().time() + timeout
        try:
            while True:
                # Read before waiting: after the link is gone there is one more
                # round for an answer that arrived right before it dropped.
                connected = self._transport.is_connected
                remaining = deadline - asyncio.get_running_loop().time()
                done, _ = await asyncio.wait({task}, timeout=max(0.0, min(_LINK_POLL_INTERVAL, remaining)))
                if done:
                    return task.result()
                if not connected:
                    raise self._disconnected(phase, outcome_unknown)
                if remaining <= 0:
                    raise NoAcknowledgement(phase, outcome_unknown=outcome_unknown)
        finally:
            task.cancel()

    @contextmanager
    def _signed_notifications(self) -> Iterator[asyncio.Queue[ParsedSignedNotification]]:
        """Every Signed notification from now on, in arrival order. Open it before
        sending the request: `_last_signed` only keeps the latest one, so an answer
        directly followed by another notification would be lost."""
        queue: asyncio.Queue[ParsedSignedNotification] = asyncio.Queue()
        self._extra_signed_queues.append(queue)
        try:
            yield queue
        finally:
            self._extra_signed_queues.remove(queue)

    async def _request(
        self,
        frame: bytes,
        is_last: Callable[[ParsedSignedNotification], bool],
        timeout: float,
        phase: str,
        *,
        outcome_unknown: bool = False,
    ) -> list[ParsedSignedNotification]:
        """Sends a signed command and collects the Signed notifications up to and
        including the first one for which `is_last` is True (multi-chunk answers
        like PROPERTIES_LIST.../PROPERTIES_LIST_END)."""
        with self._signed_notifications() as queue:

            async def _collect() -> list[ParsedSignedNotification]:
                collected = [await queue.get()]
                while not is_last(collected[-1]):
                    collected.append(await queue.get())
                return collected

            await self._write_chunked(frame, phase, outcome_unknown=outcome_unknown)
            return await self._wait(_collect(), timeout, phase, outcome_unknown=outcome_unknown)

    async def _encrypted_complete(self) -> None:
        """The EncryptedIO acknowledgement (SAL.BlueConnect.IO.Encrypted.EncryptedIO.ReadPackage):
        status byte 1=keep waiting, 2=done/success, 3=error."""
        while True:
            status, self._last_encrypted_ack = self._last_encrypted_ack, None
            if status == ENCRYPTED_ACK_COMPLETE:
                return
            if status == ENCRYPTED_ACK_ERROR:
                raise RegistrationRejected(
                    "The drive rejected the registration. Does the QR text belong to this drive, "
                    "and is it still accepting new registrations?"
                )
            self._encrypted_event.clear()
            await self._encrypted_event.wait()

    def _challenge(self) -> bytes:
        """The drive's latest challenge. Signing without one can only fail."""
        if self._last_signed is None:
            raise ChallengeMissing
        return self._last_signed.challenge

    async def wait_for_any_notification(self, timeout: float = 10.0) -> ParsedSignedNotification:
        """Waits for the first Signed notification after connecting (typically
        ENABLED right after subscribing to notifications) - returns the current
        challenge, needed for the next signed command. Returns immediately if there
        already was one."""

        async def _first() -> ParsedSignedNotification:
            while self._last_signed is None:
                self._signed_event.clear()
                await self._signed_event.wait()
            return self._last_signed

        return await self._wait(_first(), timeout, "waiting for its first notification")

    @property
    def disconnect_reason(self) -> int | None:
        """HCI reason of the last disconnect, None if unknown or still connected."""
        return None if self._transport.is_connected else self._transport.disconnect_reason

    async def wait_for_disconnect(self, timeout: float) -> bool:
        """Gives the drive time to take in the last command and close the link
        itself, as it does after a channel command. False if the link is still up."""
        deadline = asyncio.get_running_loop().time() + timeout
        while self._transport.is_connected:
            if asyncio.get_running_loop().time() >= deadline:
                return False
            await asyncio.sleep(_LINK_POLL_INTERVAL)
        return True

    async def _write_chunked(self, frame: bytes, phase: str, *, outcome_unknown: bool = False) -> None:
        # NO delay between packets: tested live that the drive disconnects
        # roughly 100-150ms after the first chunk, regardless of the number of
        # chunks - behaves like a fixed time window for the whole message, not
        # a "too fast" problem.
        async with self._link(phase, outcome_unknown=outcome_unknown):
            for part in chunk(frame):
                await self._transport.write(part)

    async def register(
        self,
        qr_text: str,
        device_address: str,
        timeout: float = 15.0,
    ) -> Credentials:
        """One-time QR code registration (phase 1).

        Outside its pairing window the drive just doesn't answer (NoAcknowledgement);
        no advertised flag tells that beforehand.

        Raises QrFormatError, ChallengeMissing, RegistrationRejected,
        NoAcknowledgement or DriveDisconnected.

        Sends two commands as a sequence (SAL.BlueConnect.API.Keys.KeyChain.RegisterRoot):
        first SET_REGISTER_KEY (RSA), then - only AFTER its acknowledgement -
        REGISTER_ROOT (HMAC-signed with the same register_key).
        """
        qr = QrText.parse(qr_text)
        self._challenge()  # don't start what the second command couldn't finish

        device_pubkey = load_device_public_key(qr.public_key_der)
        register_key = secrets.token_bytes(32)
        encrypted = rsa_pkcs1v15_encrypt(device_pubkey, register_key)

        self._last_encrypted_ack = None
        phase = "sending the registration key"
        await self._write_chunked(build_registration_frame(encrypted), phase)
        await self._wait(self._encrypted_complete(), ENCRYPTED_ACK_TIMEOUT, phase)

        # Second, necessary part of the sequence - HMAC-signed with the same
        # register_key we just generated for the RSA encryption. From here on the
        # drive may have registered us even if its answer never arrives.
        challenge = self._challenge()
        answers = await self._request(
            build_register_root_frame(register_key, challenge),
            lambda n: n.notif_type == NOTIF_ROOT_KEY,
            timeout,
            "registering (waiting for the root key)",
            outcome_unknown=True,
        )
        root = answers[-1]
        if root.root_id is None or root.root_key_wire is None:  # pragma: no cover - parse() drops those
            raise NoAcknowledgement("registering (the root key was incomplete)", outcome_unknown=True)
        return Credentials(
            device_address=device_address,
            root_id=root.root_id,
            root_key=derive_root_key(register_key, root.root_key_wire),
            qr_prefix=qr.prefix,
        )

    async def open_channel(
        self, credentials: Credentials, channel: int = 1, ack_timeout: float = CHANNEL_ACK_TIMEOUT
    ) -> bool:
        """Sends a signed channel command (phase 2, e.g. open/close the gate).
        Uses the challenge from the most recently received signed notification;
        call `wait_for_any_notification()` first, otherwise ChallengeMissing.

        Returns whether the drive acknowledged the command with its gate state.
        Seen live: a command it carries out is answered within ~0.25 s; sometimes
        it drops the link ~0.1 s after the command instead (reason 0x3b), without
        an answer - and the door does not move. So False means "most likely not
        taken": the link dropped, or no answer came within `ack_timeout`.
        Raises DriveDisconnected if the link is gone before the command is out."""
        challenge = self._challenge()
        frame = build_switch_relais_frame(credentials.root_id, channel, credentials.root_key, challenge)
        phase = f"sending channel command {channel}"
        with self._signed_notifications() as queue:
            await self._write_chunked(frame, phase, outcome_unknown=True)

            async def _gate_state() -> None:
                while (await queue.get()).notif_type != NOTIF_GATE_STATE:
                    pass

            try:
                await self._wait(_gate_state(), ack_timeout, phase, outcome_unknown=True)
            except (DriveDisconnected, NoAcknowledgement) as exc:
                self._on_log(f"channel {channel}: no acknowledgement ({exc})")
                return False
        return True

    async def read_properties(
        self, credentials: Credentials, menu_groups: Sequence[int] | None = None, timeout: float = 10.0
    ) -> dict[int, int]:
        """Reads the drive's menu/parameter table (see drive_lib.menu_settings for the
        Supramatic E4 menu-number/wire-byte mapping). Without `menu_groups`, reads
        everything (GET_PROPERTIES); with `menu_groups`, only those wire bytes are
        requested (GET_SELECTED_PROPERTIES, batched into groups of <=4 - see
        build_get_selected_properties_frame). Returns {menu_group: value}.

        Live-verified against a real Supramatic E4 (both the unfiltered GET_PROPERTIES full
        read and a single-menu GET_SELECTED_PROPERTIES read) - see protocol.py.
        """
        batches = [None] if menu_groups is None else batch_menu_groups_for_selected_properties(menu_groups)
        results: dict[int, int] = {}
        for batch in batches:
            challenge = self._challenge()
            if batch is None:
                frame = build_get_properties_frame(credentials.root_id, credentials.root_key, challenge)
            else:
                frame = build_get_selected_properties_frame(credentials.root_id, batch, credentials.root_key, challenge)
            notifications = await self._request(
                frame, lambda n: n.notif_type == NOTIF_PROPERTIES_LIST_END, timeout, "reading settings"
            )
            for notif in notifications:
                if notif.properties:
                    results.update(notif.properties)
        return results

    async def write_properties(self, credentials: Credentials, settings: dict[int, int], timeout: float = 10.0) -> None:
        """Writes menu/parameter values (see drive_lib.menu_settings for the Supramatic
        E4 menu-number/wire-byte mapping and valid values per menu). `settings` maps
        {menu_group: value}. Batched into groups of <=4 settings per SET_PROPERTIES frame,
        mirroring the official app (see build_set_properties_frame) - raises
        PropertiesRejected if the drive answers a batch with PROPERTIES_INVALID.

        Not yet verified live against real hardware (unlike open_channel/CHANNEL_1) - read
        back the current value first and double-check the menu_group/value against the
        printed operator manual before writing to real hardware.
        """
        items = list(settings.items())
        for i in range(0, len(items), 4):
            batch: list[tuple[int, int]] = items[i : i + 4]
            challenge = self._challenge()
            frame = build_set_properties_frame(credentials.root_id, batch, credentials.root_key, challenge)
            notifications = await self._request(
                frame,
                lambda n: n.notif_type in (NOTIF_PROPERTY_ACCEPTED, NOTIF_PROPERTIES_INVALID),
                timeout,
                "writing settings",
                outcome_unknown=True,
            )
            if notifications[-1].notif_type == NOTIF_PROPERTIES_INVALID:
                raise PropertiesRejected(f"Drive rejected property batch {batch}")

    async def read_log(self, credentials: Credentials, timeout: float = 15.0) -> list[tuple[int, int, bytes]]:
        """Reads the drive's security/access audit log (GET_LOG) - see
        drive_lib.device_log for LogTag names, per-tag field decoding and timestamp
        conversion. Returns a list of (log_tag, timestamp_raw, data) tuples, oldest or
        newest first as the drive sends them (not reordered here).

        Live-verified against a real Supramatic E4: correctly returned its two real log
        entries (REGISTER_ROOT from the registration in this same session, then an
        IMPULS_WITH_CLOCK from a channel toggle a few seconds later - both plausible and
        matching the actual session timeline), newest first.
        """
        challenge = self._challenge()
        frame = build_get_log_frame(credentials.root_id, credentials.root_key, challenge)
        notifications = await self._request(frame, lambda n: n.notif_type == NOTIF_LOG_END, timeout, "reading the log")
        return [n.log_entry for n in notifications if n.log_entry is not None]

    async def read_service_data(self, credentials: Credentials, timeout: float = 15.0) -> dict[int, int]:
        """Reads the drive's service/diagnostics counters (READ_SERVICE_DATA) - operating
        hours, door cycles, maintenance counters, ... - see
        drive_lib.device_log.SERVICE_TYPE_NAMES. Returns {service_type: value}.

        Live-verified against a real Supramatic E4: all 18 wire-byte counters (0-17, plus
        one unmapped 18) came back with plausible values (e.g. operating hours=43,
        complete door cycles=12) - also how a transcription error in SERVICE_TYPE_NAMES
        (wire byte 17 mislabeled as "ENGINE_RUNTIME" instead of the correct
        "ELEMENTS_COUNTER" mapping) was caught.
        """
        challenge = self._challenge()
        frame = build_read_service_data_frame(credentials.root_id, credentials.root_key, challenge)
        notifications = await self._request(
            frame, lambda n: n.notif_type == NOTIF_SERVICE_DATA_END, timeout, "reading the service data"
        )
        results: dict[int, int] = {}
        for notif in notifications:
            if notif.service_data:
                results.update(notif.service_data)
        return results
