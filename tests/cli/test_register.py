"""The CLI's `register` and `exec` from the arguments to the key file, with a fake radio."""

import asyncio
import os
import struct
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import garage_door_ble_cli  # noqa: F401  (puts the library on sys.path)
from drive_lib import BC_SERVICE, Credentials
from drive_lib import protocol as p
from drive_lib.advertisement import COMPANY_ID
from drive_lib.transport import BleTransport
from garage_door_ble_cli import cli

ADDRESS = "AA:BB:CC:DD:EE:FF"
SERIAL = 300000000000000017


def _qr_text(serial: int = SERIAL) -> str:
    import base64

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
    der = key.public_bytes(encoding=Encoding.DER, format=PublicFormat.SubjectPublicKeyInfo)
    return f"020201000{serial:020d}" + base64.b64encode(der).decode()


class FakeDrive(BleTransport):
    """Acknowledges everything: enough to run the CLI's happy path."""

    def __init__(self, fail_disconnect: bool = False, reason: int | None = None, refuse: bool = False):
        self._reason = reason
        self._refuse = refuse
        self.received = b""
        self.up = False
        self._fail_disconnect = fail_disconnect

    async def connect(self):
        self.up = True

    async def disconnect(self):
        self.up = False
        if self._fail_disconnect:
            raise RuntimeError("stack hiccup")

    @property
    def is_connected(self):
        return self.up

    @property
    def disconnect_reason(self):
        return self._reason

    async def start_notify(self, callback):
        self._callback = callback
        self._signed(p.NOTIF_ENABLED, b"")

    async def stop_notify(self):
        pass

    def _signed(self, notif_type, payload):
        body = os.urandom(8) + struct.pack("<H", notif_type) + b"\0\0" + payload
        self._callback(bytes([p.ROUTING_SIGNED]) + struct.pack("<H", len(body) + 3) + body)

    async def write(self, data):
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
            asyncio.get_running_loop().call_soon(self._callback, frame)
        else:
            asyncio.get_running_loop().call_soon(self._signed, p.NOTIF_ROOT_KEY, struct.pack("<H", 42) + os.urandom(32))


class FakeRadio:
    def __init__(self, drive, status_bit6=True, serial=SERIAL, has_admin=False):
        self.drive = drive
        self.transports = 0
        status = 0b00000101 | (0b00100000 if status_bit6 else 0) | (0b00001000 if has_admin else 0)
        self._payloads = [bytes([1, 2, status, 0, 0, 0]), bytes(9) + serial.to_bytes(8, "little")]

    def scanner_factory(self, detection_callback, adapter=None):
        async def start():
            for payload in self._payloads:
                detection_callback(
                    SimpleNamespace(address=ADDRESS),
                    SimpleNamespace(service_uuids=[BC_SERVICE], rssi=-70, manufacturer_data={COMPANY_ID: payload}),
                )

        async def stop():
            pass

        return SimpleNamespace(start=start, stop=stop)

    async def transport(self, address):
        self.transports += 1
        return self.drive


@pytest.fixture
def run(monkeypatch, tmp_path):
    def _run(radio, *argv):
        @asynccontextmanager
        async def _open(proxy, adapter, on_log):
            yield radio

        monkeypatch.setattr(cli, "open_radio", _open)
        monkeypatch.setattr(sys, "argv", ["garage-door-ble", "--config-dir", str(tmp_path), *argv])
        cli.main()

    return _run


@pytest.fixture
def qr_file(tmp_path):
    path = tmp_path / "qr.txt"
    path.write_text(_qr_text())
    return str(path)


def _register(qr_file, *extra, address=ADDRESS):
    return ("register", "--address", address, "--qr-file", qr_file, "--timeout", "0", *extra)


def test_register_saves_the_key(run, qr_file, tmp_path, capsys):
    run(FakeRadio(FakeDrive()), *_register(qr_file))
    path = tmp_path / "credentials" / "AA-BB-CC-DD-EE-FF.json"
    assert path.stat().st_mode & 0o777 == 0o600
    credentials = Credentials.load(path)
    assert credentials.root_id == 42
    output = "".join(capsys.readouterr())
    assert credentials.root_key.hex() not in output
    assert str(SERIAL) not in output


def test_register_succeeds_even_if_disconnecting_fails(run, qr_file, tmp_path):
    run(FakeRadio(FakeDrive(fail_disconnect=True)), *_register(qr_file))
    assert Credentials.load_for_device(ADDRESS, tmp_path).root_id == 42


def test_register_with_saved_qr_text(run, tmp_path):
    radio = FakeRadio(FakeDrive())
    run(radio, "save-qr", _qr_text())
    run(radio, "register", "--address", ADDRESS, "--timeout", "0")
    assert Credentials.load_for_device(ADDRESS, tmp_path).root_id == 42


@pytest.mark.parametrize(
    ("radio_kwargs", "address", "message"),
    [
        ({"serial": SERIAL + 1}, ADDRESS, "belongs to drive"),
        ({}, "11:22:33:44:55:66", "not found"),
    ],
)
def test_register_stops_before_connecting(run, qr_file, capsys, radio_kwargs, address, message):
    radio = FakeRadio(FakeDrive(), **radio_kwargs)
    with pytest.raises(SystemExit) as err:
        run(radio, *_register(qr_file, address=address))
    assert err.value.code == 1
    assert message in capsys.readouterr().err
    assert radio.transports == 0


def test_register_ignores_status_bit6(run, qr_file, tmp_path):
    """Its meaning is unclear: drives send it while they refuse a pairing, so only the drive can tell."""
    run(FakeRadio(FakeDrive(), status_bit6=False), *_register(qr_file))
    assert Credentials.load_for_device(ADDRESS, tmp_path).root_id == 42


def test_register_does_not_replace_a_key(run, qr_file, tmp_path):
    Credentials(device_address=ADDRESS, root_id=7, root_key=bytes(32)).save(config_dir=tmp_path)
    radio = FakeRadio(FakeDrive())
    with pytest.raises(SystemExit, match="already is a key"):
        run(radio, *_register(qr_file))
    assert radio.transports == 0
    run(radio, *_register(qr_file, "--force"))
    assert Credentials.load_for_device(ADDRESS, tmp_path).root_id == 42


def test_register_checks_the_key_file_before_connecting(run, qr_file, tmp_path):
    radio = FakeRadio(FakeDrive())
    with pytest.raises(SystemExit, match="Can't store a key"):
        run(radio, *_register(qr_file, "--force", "--key-file", str(tmp_path)))
    assert radio.transports == 0


@pytest.mark.parametrize("has_admin", [True, False])
def test_refused_registration_hints_at_the_reset(run, qr_file, capsys, has_admin):
    drive = FakeDrive(reason=0x3B, refuse=True)
    with pytest.raises(SystemExit):
        run(FakeRadio(drive, has_admin=has_admin), *_register(qr_file))
    assert ("already has an admin" in capsys.readouterr().err) is has_admin


def test_exec_does_not_report_success_if_the_link_was_lost(run, tmp_path, capsys):
    Credentials(device_address=ADDRESS, root_id=7, root_key=bytes(32)).save(config_dir=tmp_path)
    with pytest.raises(SystemExit):
        run(FakeRadio(FakeDrive(reason=0x08, refuse=True)), "exec", "--address", ADDRESS, "impulse")
    assert "may have carried out" in capsys.readouterr().err


def test_exec_reports_that_the_drive_closed_the_link(run, tmp_path, capsys):
    class ClosingDrive(FakeDrive):
        async def write(self, data):
            self.received += data
            if len(self.received) >= struct.unpack_from("<H", self.received, 1)[0]:
                self.up = False

    Credentials(device_address=ADDRESS, root_id=7, root_key=bytes(32)).save(config_dir=tmp_path)
    run(FakeRadio(ClosingDrive()), "exec", "--address", ADDRESS, "impulse")
    assert "the drive closed the connection" in capsys.readouterr().err
