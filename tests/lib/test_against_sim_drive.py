"""DriveClient against the simulated drive: registration and channels end to end."""

import pytest
from sim_drive import REJECT_REASON, SimDrive

import custom_components.garage_door_ble.drive_lib.client as client_module
from custom_components.garage_door_ble.drive_lib import protocol as p
from custom_components.garage_door_ble.drive_lib.client import DriveClient
from custom_components.garage_door_ble.drive_lib.credentials import Credentials
from custom_components.garage_door_ble.drive_lib.errors import (
    DriveDisconnected,
    NoAcknowledgement,
    RegistrationRejected,
)

from .qr_texts import PREFIX_V2, PREFIX_V3

ADDRESS = "AA:BB:CC:DD:EE:FF"


async def _register(drive: SimDrive, qr_text: str, answer_within: float) -> Credentials:
    async with DriveClient(drive.transport()) as client:
        await client.wait_for_any_notification(timeout=1.0)
        return await client.register(qr_text, ADDRESS, timeout=answer_within)


async def _send(drive: SimDrive, creds: Credentials, channel: int) -> DriveClient:
    async with DriveClient(drive.transport()) as client:
        await client.wait_for_any_notification(timeout=1.0)
        assert await client.open_channel(creds, channel)
        return client


@pytest.mark.parametrize(("version", "prefix"), [(2, PREFIX_V2), (3, PREFIX_V3)])
async def test_registered_key_switches_channels(version: int, prefix: str) -> None:
    drive = SimDrive()
    creds = await _register(drive, drive.qr_text(version), answer_within=1.0)

    assert creds.qr_prefix == prefix
    assert drive.keys == {creds.root_id: creds.root_key}

    await _send(drive, creds, 4)
    await _send(drive, creds, 5)
    assert drive.received_channels == [4, 5]
    assert drive.rejected == []
    assert drive.connections == 3


async def test_closed_pairing_window_gets_no_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "ENCRYPTED_ACK_TIMEOUT", 0.2)
    drive = SimDrive(pairing_window_open=False)
    with pytest.raises(NoAcknowledgement):
        await _register(drive, drive.qr_text(), answer_within=0.2)
    assert drive.keys == {}
    assert drive.rejected == ["pairing window closed"]


async def test_qr_text_of_another_drive_is_rejected() -> None:
    drive, other = SimDrive(), SimDrive(key_slot=1)
    # Rejected right away, or - if the decryption yields a plausible key - at REGISTER_ROOT.
    with pytest.raises((RegistrationRejected, DriveDisconnected)):
        await _register(drive, other.qr_text(), answer_within=1.0)
    assert drive.keys == {}


async def test_old_key_after_bluetooth_reset_is_refused() -> None:
    drive = SimDrive()
    creds = drive.paired(ADDRESS)
    drive.forget()

    async with DriveClient(drive.transport()) as client:
        await client.wait_for_any_notification(timeout=1.0)
        assert not await client.open_channel(creds, 1)
        assert client.disconnect_reason == REJECT_REASON
    assert drive.received_channels == []


async def test_signature_over_a_stale_challenge_is_refused() -> None:
    drive = SimDrive()
    creds = drive.paired(ADDRESS)
    transport = drive.transport()
    async with DriveClient(transport) as client:
        await client.wait_for_any_notification(timeout=1.0)
        stale = client._challenge()
        await client.open_channel(creds, 1)
        await client.wait_for_any_notification(timeout=1.0)
        for part in p.chunk(p.build_switch_relais_frame(creds.root_id, 1, creds.root_key, stale)):
            await transport.write(part)
    assert drive.received_channels == [1]
    assert drive.rejected == ["wrong signature"]


async def test_channel_6_makes_the_drive_hang_up() -> None:
    drive = SimDrive()
    creds = drive.paired(ADDRESS)
    async with DriveClient(drive.transport()) as client:
        await client.wait_for_any_notification(timeout=1.0)
        assert not await client.open_channel(creds, 6)
        assert await client.wait_for_disconnect(timeout=1.0)
    assert drive.received_channels == [6]


async def test_a_swallowed_command_is_not_acknowledged() -> None:
    """Live: now and then the drive drops the link right after a command,
    without its gate state, and the door stands. Sent again, it is taken."""
    drive = SimDrive(swallow_commands=1)
    creds = drive.paired(ADDRESS)
    async with DriveClient(drive.transport()) as client:
        await client.wait_for_any_notification(timeout=1.0)
        assert not await client.open_channel(creds, 4)
        assert client.disconnect_reason == 0x3B
    assert drive.received_channels == []
    await _send(drive, creds, 4)
    assert drive.received_channels == [4]


async def test_drive_hangs_up_in_the_middle_of_a_frame() -> None:
    drive = SimDrive(drop_after_chunks=1)
    creds = drive.paired(ADDRESS)
    with pytest.raises(DriveDisconnected) as err:
        await _send(drive, creds, 1)
    assert err.value.outcome_unknown
    assert drive.received_channels == []
