"""HoermannClient against the simulated drive: registration and channels end to end."""

import pytest
from sim_drive import REJECT_REASON, SimDrive

import custom_components.hoermann_ble.hoermann_lib.client as client_module
from custom_components.hoermann_ble.hoermann_lib import protocol as p
from custom_components.hoermann_ble.hoermann_lib.client import HoermannClient
from custom_components.hoermann_ble.hoermann_lib.errors import (
    DriveDisconnected,
    NoAcknowledgement,
    RegistrationRejected,
)

from .qr_texts import PREFIX_V2, PREFIX_V3

ADDRESS = "AA:BB:CC:DD:EE:FF"


async def _register(drive: SimDrive, qr_text: str, **kwargs):
    async with HoermannClient(drive.transport()) as client:
        await client.wait_for_any_notification(timeout=1.0)
        return await client.register(qr_text, ADDRESS, **kwargs)


async def _send(drive: SimDrive, creds, channel: int) -> HoermannClient:
    async with HoermannClient(drive.transport()) as client:
        await client.wait_for_any_notification(timeout=1.0)
        await client.open_channel(creds, channel)
        await client.wait_for_any_notification(timeout=1.0)
        return client


@pytest.mark.parametrize(("version", "prefix"), [(2, PREFIX_V2), (3, PREFIX_V3)])
async def test_registered_key_switches_channels(version, prefix):
    drive = SimDrive()
    creds = await _register(drive, drive.qr_text(version), timeout=1.0)

    assert creds.qr_prefix == prefix
    assert drive.keys == {creds.root_id: creds.root_key}

    await _send(drive, creds, 4)
    await _send(drive, creds, 5)
    assert drive.received_channels == [4, 5]
    assert drive.rejected == []
    assert drive.connections == 3


async def test_closed_pairing_window_gets_no_answer(monkeypatch):
    monkeypatch.setattr(client_module, "ENCRYPTED_ACK_TIMEOUT", 0.2)
    drive = SimDrive(pairing_window_open=False)
    with pytest.raises(NoAcknowledgement):
        await _register(drive, drive.qr_text(), timeout=0.2)
    assert drive.keys == {}
    assert drive.rejected == ["pairing window closed"]


async def test_qr_text_of_another_drive_is_rejected():
    drive, other = SimDrive(), SimDrive(key_slot=1)
    # Rejected right away, or - if the decryption yields a plausible key - at REGISTER_ROOT.
    with pytest.raises((RegistrationRejected, DriveDisconnected)):
        await _register(drive, other.qr_text(), timeout=1.0)
    assert drive.keys == {}


async def test_old_key_after_bluetooth_reset_is_refused():
    drive = SimDrive()
    creds = drive.paired(ADDRESS)
    drive.forget()

    async with HoermannClient(drive.transport()) as client:
        await client.wait_for_any_notification(timeout=1.0)
        await client.open_channel(creds, 1)
        assert await client.wait_for_disconnect(timeout=1.0)
        assert client.disconnect_reason == REJECT_REASON
    assert drive.received_channels == []


async def test_signature_over_a_stale_challenge_is_refused():
    drive = SimDrive()
    creds = drive.paired(ADDRESS)
    transport = drive.transport()
    async with HoermannClient(transport) as client:
        await client.wait_for_any_notification(timeout=1.0)
        stale = client._challenge()
        await client.open_channel(creds, 1)
        await client.wait_for_any_notification(timeout=1.0)
        for part in p.chunk(p.build_switch_relais_frame(creds.root_id, 1, creds.root_key, stale)):
            await transport.write(part)
    assert drive.received_channels == [1]
    assert drive.rejected == ["wrong signature"]


async def test_channel_6_makes_the_drive_hang_up():
    drive = SimDrive()
    creds = drive.paired(ADDRESS)
    async with HoermannClient(drive.transport()) as client:
        await client.wait_for_any_notification(timeout=1.0)
        await client.open_channel(creds, 6)
        assert await client.wait_for_disconnect(timeout=1.0)
    assert drive.received_channels == [6]


async def test_drive_hangs_up_in_the_middle_of_a_frame():
    drive = SimDrive(drop_after_chunks=1)
    creds = drive.paired(ADDRESS)
    with pytest.raises(DriveDisconnected) as err:
        await _send(drive, creds, 1)
    assert err.value.outcome_unknown
    assert drive.received_channels == []
