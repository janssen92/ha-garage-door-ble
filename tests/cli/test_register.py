"""The CLI's `register` and `exec` from the arguments to the key file, with a fake radio."""

import asyncio
import base64
import os
import struct
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol

import pytest
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from drive_lib import BC_SERVICE, Credentials
from drive_lib import protocol as p
from drive_lib.advertisement import COMPANY_ID
from drive_lib.transport import BleTransport
from garage_door_ble_cli import cli

ADDRESS = "AA:BB:CC:DD:EE:FF"
SERIAL = 300000000000000017


def _qr_text(serial: int = SERIAL) -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    der = key.public_bytes(encoding=Encoding.DER, format=PublicFormat.SubjectPublicKeyInfo)
    return f"020201000{serial:020d}" + base64.b64encode(der).decode()


class FakeDrive(BleTransport):
    """Acknowledges everything: enough to run the CLI's happy path."""

    def __init__(self, fail_disconnect: bool = False, reason: int | None = None, refuse: bool = False) -> None:
        self._reason = reason
        self._refuse = refuse
        self.received = b""
        self.up = False
        self._fail_disconnect = fail_disconnect
        self._callback: Callable[[bytes], None] | None = None

    async def connect(self) -> None:
        self.up = True

    async def disconnect(self) -> None:
        self.up = False
        if self._fail_disconnect:
            raise RuntimeError("stack hiccup")

    @property
    def is_connected(self) -> bool:
        return self.up

    @property
    def disconnect_reason(self) -> int | None:
        return self._reason

    async def start_notify(self, callback: Callable[[bytes], None]) -> None:
        self._callback = callback
        self._signed(p.NOTIF_ENABLED, b"")

    async def stop_notify(self) -> None:
        pass

    def _signed(self, notif_type: int, payload: bytes) -> None:
        assert self._callback is not None, "not subscribed"
        body = os.urandom(8) + struct.pack("<H", notif_type) + b"\0\0" + payload
        self._callback(bytes([p.ROUTING_SIGNED]) + struct.pack("<H", len(body) + 3) + body)

    async def write(self, data: bytes) -> None:
        if self._refuse:
            self.up = False
            return
        self.received += data
        length = struct.unpack_from("<H", self.received, 1)[0]
        if len(self.received) < length:
            return
        routing, self.received = self.received[0], b""
        if routing == p.ROUTING_ENCRYPTED:
            frame = bytes([p.ROUTING_ENCRYPTED, 4, 0, p.ENCRYPTED_ACK_COMPLETE])
            assert self._callback is not None, "not subscribed"
            asyncio.get_running_loop().call_soon(self._callback, frame)
        else:
            asyncio.get_running_loop().call_soon(self._signed, p.NOTIF_ROOT_KEY, struct.pack("<H", 42) + os.urandom(32))


class FakeRadio:
    def __init__(
        self, drive: FakeDrive, status_bit6: bool = True, serial: int = SERIAL, has_admin: bool = False
    ) -> None:
        self.drive = drive
        self.transports = 0
        status = 0b00000101 | (0b00100000 if status_bit6 else 0) | (0b00001000 if has_admin else 0)
        self._payloads = [bytes([1, 2, status, 0, 0, 0]), bytes(9) + serial.to_bytes(8, "little")]

    def scanner_factory(
        self, detection_callback: Callable[[BLEDevice, AdvertisementData], None], adapter: str | None = None
    ) -> SimpleNamespace:
        async def start() -> None:
            for payload in self._payloads:
                detection_callback(
                    BLEDevice(ADDRESS, None, None),
                    AdvertisementData(
                        local_name=None,
                        manufacturer_data={COMPANY_ID: payload},
                        service_data={},
                        service_uuids=[BC_SERVICE],
                        tx_power=None,
                        rssi=-70,
                        platform_data=(),
                    ),
                )

        async def stop() -> None:
            pass

        return SimpleNamespace(start=start, stop=stop)

    async def transport(self, address: str) -> FakeDrive:
        self.transports += 1
        return self.drive


class Run(Protocol):
    def __call__(self, radio: FakeRadio, *argv: str) -> None:
        """Runs the CLI with `argv` against `radio`."""


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Run:
    def _run(radio: FakeRadio, *argv: str) -> None:
        @asynccontextmanager
        async def _open(
            proxy: str | None, adapter: str | None, on_log: Callable[[str], None]
        ) -> AsyncIterator[FakeRadio]:
            yield radio

        monkeypatch.setattr(cli, "open_radio", _open)
        monkeypatch.setattr(sys, "argv", ["garage-door-ble", "--config-dir", str(tmp_path), *argv])
        cli.main()

    return _run


@pytest.fixture
def qr_file(tmp_path: Path) -> str:
    path = tmp_path / "qr.txt"
    path.write_text(_qr_text())
    return str(path)


def _register(qr_file: str, *extra: str, address: str = ADDRESS) -> tuple[str, ...]:
    return ("register", "--address", address, "--qr-file", qr_file, "--timeout", "0", *extra)


def test_register_saves_the_key(run: Run, qr_file: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(FakeRadio(FakeDrive()), *_register(qr_file))
    path = tmp_path / "credentials" / "AA-BB-CC-DD-EE-FF.json"
    assert path.stat().st_mode & 0o777 == 0o600
    credentials = Credentials.load(path)
    assert credentials.root_id == 42
    output = "".join(capsys.readouterr())
    assert credentials.root_key.hex() not in output
    assert str(SERIAL) not in output


def test_register_succeeds_even_if_disconnecting_fails(run: Run, qr_file: str, tmp_path: Path) -> None:
    run(FakeRadio(FakeDrive(fail_disconnect=True)), *_register(qr_file))
    assert Credentials.load_for_device(ADDRESS, tmp_path).root_id == 42


def test_register_with_saved_qr_text(run: Run, tmp_path: Path) -> None:
    radio = FakeRadio(FakeDrive())
    run(radio, "save-qr", _qr_text())
    run(radio, "register", "--address", ADDRESS, "--timeout", "0")
    assert Credentials.load_for_device(ADDRESS, tmp_path).root_id == 42


@pytest.mark.parametrize(
    ("serial", "address", "message"),
    [
        (SERIAL + 1, ADDRESS, "belongs to drive"),
        (SERIAL, "11:22:33:44:55:66", "not found"),
    ],
)
def test_register_stops_before_connecting(
    run: Run, qr_file: str, capsys: pytest.CaptureFixture[str], serial: int, address: str, message: str
) -> None:
    radio = FakeRadio(FakeDrive(), serial=serial)
    with pytest.raises(SystemExit) as err:
        run(radio, *_register(qr_file, address=address))
    assert err.value.code == 1
    assert message in capsys.readouterr().err
    assert radio.transports == 0


def test_register_ignores_status_bit6(run: Run, qr_file: str, tmp_path: Path) -> None:
    """Its meaning is unclear: drives send it while they refuse a pairing, so only the drive can tell."""
    run(FakeRadio(FakeDrive(), status_bit6=False), *_register(qr_file))
    assert Credentials.load_for_device(ADDRESS, tmp_path).root_id == 42


def test_register_does_not_replace_a_key(run: Run, qr_file: str, tmp_path: Path) -> None:
    Credentials(device_address=ADDRESS, root_id=7, root_key=bytes(32)).save(config_dir=tmp_path)
    radio = FakeRadio(FakeDrive())
    with pytest.raises(SystemExit, match="already is a key"):
        run(radio, *_register(qr_file))
    assert radio.transports == 0
    run(radio, *_register(qr_file, "--force"))
    assert Credentials.load_for_device(ADDRESS, tmp_path).root_id == 42


def test_register_checks_the_key_file_before_connecting(run: Run, qr_file: str, tmp_path: Path) -> None:
    radio = FakeRadio(FakeDrive())
    with pytest.raises(SystemExit, match="Can't store a key"):
        run(radio, *_register(qr_file, "--force", "--key-file", str(tmp_path)))
    assert radio.transports == 0


@pytest.mark.parametrize("has_admin", [True, False])
def test_refused_registration_hints_at_the_reset(
    run: Run, qr_file: str, capsys: pytest.CaptureFixture[str], has_admin: bool
) -> None:
    drive = FakeDrive(reason=0x3B, refuse=True)
    with pytest.raises(SystemExit):
        run(FakeRadio(drive, has_admin=has_admin), *_register(qr_file))
    assert ("already has an admin" in capsys.readouterr().err) is has_admin


def test_exec_does_not_report_success_if_the_link_was_lost(
    run: Run, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    Credentials(device_address=ADDRESS, root_id=7, root_key=bytes(32)).save(config_dir=tmp_path)
    with pytest.raises(SystemExit, match="did not acknowledge"):
        run(FakeRadio(FakeDrive(reason=0x08, refuse=True)), "exec", "--address", ADDRESS, "impulse")
    assert "may have carried out" in capsys.readouterr().err


def test_exec_reports_that_the_drive_closed_the_link(
    run: Run, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class ClosingDrive(FakeDrive):
        async def write(self, data: bytes) -> None:
            self.received += data
            if len(self.received) >= struct.unpack_from("<H", self.received, 1)[0]:
                self._signed(p.NOTIF_GATE_STATE, bytes(16))  # answer, then hang up
                self.up = False

    Credentials(device_address=ADDRESS, root_id=7, root_key=bytes(32)).save(config_dir=tmp_path)
    run(FakeRadio(ClosingDrive()), "exec", "--address", ADDRESS, "impulse")
    assert "the drive closed the connection" in capsys.readouterr().err
