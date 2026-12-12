"""Config flow: finding the drive, pairing against the simulated drive, reconfigure."""

from __future__ import annotations

import base64
import logging
import time
from collections.abc import Iterator
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from lib.qr_texts import SERIAL_V2, SERIAL_V3
from pytest_homeassistant_custom_component.common import MockConfigEntry
from sim_drive import SimDrive

from custom_components.garage_door_ble.config_flow import CONF_QR_TEXT
from custom_components.garage_door_ble.const import (
    CONF_QR_PREFIX,
    CONF_ROOT_ID,
    CONF_ROOT_KEY,
    DOMAIN,
    STATUS_PACKET_TTL,
)
from custom_components.garage_door_ble.drive_lib import ChallengeMissing
from custom_components.garage_door_ble.drive_lib import client as client_module
from custom_components.garage_door_ble.drive_lib.protocol import QrText

from .conftest import ADDRESS, full_payload, long_packet, service_info, short_packet


def _window(serial: int = SERIAL_V2, *, open_: bool = True) -> tuple[bytes, bytes]:
    """The drive's two packets: the long one with the serial number, the short
    one with the pairing window."""
    return long_packet(serial=serial), short_packet(serial=serial, pairing_window=open_)


# The simulated drive's v2 QR texts carry SERIAL_V2, so its advertisement must too.
OPEN_WINDOW = _window()


LAST_SEEN = "test_last_seen"


@pytest.fixture(autouse=True)
def last_seen(hass: HomeAssistant) -> Iterator[None]:
    """Home Assistant's Bluetooth: only the latest advertisement per address."""
    seen: dict[str, BluetoothServiceInfoBleak] = hass.data.setdefault(LAST_SEEN, {})
    with patch(
        "custom_components.garage_door_ble.config_flow.async_last_service_info",
        side_effect=lambda _hass, address, connectable=True: seen.get(address),
    ):
        yield


@pytest.fixture(autouse=True)
def no_entry_setup():
    with patch("custom_components.garage_door_ble.async_setup_entry", return_value=True) as mock:
        yield mock


@pytest.fixture
def drive() -> Iterator[SimDrive]:
    """The drive behind Home Assistant's Bluetooth: connectable and in range."""
    sim = SimDrive()
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(),
        ),
        patch(
            "custom_components.garage_door_ble.controller.establish_connection",
            side_effect=lambda *a, **k: sim.bleak_client(),
        ),
    ):
        yield sim


async def _advertise(hass: HomeAssistant, packets: tuple[bytes, ...]) -> None:
    for payload in packets:
        hass.data[LAST_SEEN][ADDRESS] = service_info(payload)


async def _discover(hass: HomeAssistant, packets: tuple[bytes, ...] = OPEN_WINDOW) -> dict:
    """Discovery comes with the long packet; the short one is the latest seen."""
    await _advertise(hass, packets)
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(packets[0])
    )


async def _to_pairing(hass: HomeAssistant, packets: tuple[bytes, ...] = OPEN_WINDOW) -> str:
    result = await _discover(hass, packets)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "choose"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "pair"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair"
    return result["flow_id"]


async def _enter(hass: HomeAssistant, flow_id: str, qr_text: str) -> dict:
    return await hass.config_entries.flow.async_configure(flow_id, {CONF_QR_TEXT: qr_text})


# -- finding the drive ---------------------------------------------------------


async def test_discovery_sensors_only(hass: HomeAssistant) -> None:
    result = await _discover(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "sensors_only"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == ADDRESS
    assert CONF_ROOT_KEY not in result["data"]


async def test_discovery_already_configured(hass: HomeAssistant, entry_with_key: MockConfigEntry) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(full_payload()[6:23])
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_step_lists_discovered(hass: HomeAssistant) -> None:
    with patch(
        "custom_components.garage_door_ble.config_flow.async_discovered_service_info",
        return_value=[service_info(full_payload()[:6])],
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "choose"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "sensors_only"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_ROOT_KEY not in result["data"]


async def test_user_step_no_devices(hass: HomeAssistant) -> None:
    with patch("custom_components.garage_door_ble.config_flow.async_discovered_service_info", return_value=[]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


# -- pairing -------------------------------------------------------------------


@pytest.mark.parametrize("version", [2, 3])
async def test_pairing_stores_the_key(hass: HomeAssistant, drive: SimDrive, version: int) -> None:
    flow_id = await _to_pairing(hass, _window(SERIAL_V2 if version == 2 else SERIAL_V3))
    qr = drive.qr_text(version)
    result = await _enter(hass, flow_id, qr)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert bytes.fromhex(data[CONF_ROOT_KEY]) == drive.keys[data[CONF_ROOT_ID]]
    assert data[CONF_QR_PREFIX] == QrText.parse(qr).prefix
    assert drive.rejected == []


async def test_qr_errors_can_be_corrected(hass: HomeAssistant, drive: SimDrive) -> None:
    flow_id = await _to_pairing(hass)
    result = await _enter(hass, flow_id, "not a qr code")
    assert result["errors"] == {"base": "qr_invalid"}
    result = await _enter(hass, flow_id, drive.qr_text()[:-20])
    assert result["errors"] == {"base": "qr_invalid"}
    assert drive.connections == 0
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_qr_of_another_drive(hass: HomeAssistant, drive: SimDrive) -> None:
    flow_id = await _to_pairing(hass, _window(serial=12345))  # a different serial
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["errors"] == {"base": "qr_wrong_drive"}
    assert drive.connections == 0


async def test_pairing_window_closed_per_advertisement(hass: HomeAssistant, drive: SimDrive) -> None:
    flow_id = await _to_pairing(hass, _window(open_=False))
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["errors"] == {"base": "pairing_window_closed"}
    assert drive.connections == 0

    # The user presses the Bluetooth button and tries again; only the short packet changes.
    await _advertise(hass, OPEN_WINDOW[1:])
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_drive_does_not_answer(hass: HomeAssistant, drive: SimDrive, monkeypatch) -> None:
    """Outside its pairing window the drive just stays silent."""
    monkeypatch.setattr(client_module, "ENCRYPTED_ACK_TIMEOUT", 0.2)
    drive.pairing_window_open = False
    flow_id = await _to_pairing(hass)
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["errors"] == {"base": "pairing_window_closed"}


async def test_drive_with_another_key(hass: HomeAssistant, drive: SimDrive) -> None:
    """Same serial, different RSA key - e.g. a QR text typed from another nameplate."""
    flow_id = await _to_pairing(hass)
    result = await _enter(hass, flow_id, SimDrive(key_slot=1).qr_text())
    assert result["errors"] == {"base": "registration_rejected"}
    assert drive.keys == {}


async def test_link_drops_during_pairing(hass: HomeAssistant, drive: SimDrive) -> None:
    drive.drop_after_chunks = 1
    flow_id = await _to_pairing(hass)
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["errors"] == {"base": "disconnected"}
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_drive_out_of_reach(hass: HomeAssistant) -> None:
    flow_id = await _to_pairing(hass)
    with patch(
        "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address", return_value=None
    ):
        result = await _enter(hass, flow_id, SimDrive().qr_text())
    assert result["errors"] == {"base": "cannot_connect"}


async def test_neither_qr_text_nor_key_in_the_log(hass: HomeAssistant, drive: SimDrive, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    flow_id = await _to_pairing(hass)
    qr = drive.qr_text()
    await _enter(hass, flow_id, qr[:-8])
    result = await _enter(hass, flow_id, qr)
    key = result["data"][CONF_ROOT_KEY]
    assert key not in caplog.text
    assert qr[29:60] not in caplog.text
    assert qr[:29] not in caplog.text


# -- reconfigure -----------------------------------------------------------------


async def test_reconfigure_pairs_a_sensors_only_entry(
    hass: HomeAssistant, entry_sensors_only: MockConfigEntry, drive: SimDrive
) -> None:
    await _advertise(hass, OPEN_WINDOW)
    result = await entry_sensors_only.start_reconfigure_flow(hass)
    assert result["step_id"] == "pair"
    result = await _enter(hass, result["flow_id"], drive.qr_text())
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "paired"
    data = entry_sensors_only.data
    assert bytes.fromhex(data[CONF_ROOT_KEY]) == drive.keys[data[CONF_ROOT_ID]]


async def test_unexpected_drive_error(hass: HomeAssistant, drive: SimDrive) -> None:
    flow_id = await _to_pairing(hass)
    with patch("custom_components.garage_door_ble.config_flow.async_register", side_effect=ChallengeMissing):
        result = await _enter(hass, flow_id, drive.qr_text())
    assert result["errors"] == {"base": "unknown"}


async def test_reconfigure_without_advertisement(
    hass: HomeAssistant, entry_sensors_only: MockConfigEntry, drive: SimDrive
) -> None:
    """Nothing seen yet: the pairing window is unknown, so the drive gets asked."""
    result = await entry_sensors_only.start_reconfigure_flow(hass)
    result = await _enter(hass, result["flow_id"], drive.qr_text())
    assert result["reason"] == "paired"


async def test_root_key_lost_after_registering(hass: HomeAssistant, drive: SimDrive) -> None:
    """The drive handed out a key, the answer never arrived: no cheerful 'try again'."""
    drive.lose_root_key = True
    flow_id = await _to_pairing(hass)
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["errors"] == {"base": "outcome_unknown"}
    assert len(drive.keys) == 1


async def test_old_status_packet_does_not_block_pairing(hass: HomeAssistant, drive: SimDrive) -> None:
    """Found while the window was closed; since then the idle drive sent only its
    long packet. The user pressed the Bluetooth button meanwhile - ask the drive."""
    flow_id = await _to_pairing(hass, _window(open_=False))
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["errors"] == {"base": "pairing_window_closed"}  # the closed window was seen
    await _advertise(hass, OPEN_WINDOW[:1])
    later = time.monotonic() + STATUS_PACKET_TTL
    with patch("custom_components.garage_door_ble.config_flow.time.monotonic", return_value=later):
        result = await _enter(hass, flow_id, drive.qr_text())
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_qr_text_with_a_broken_key(hass: HomeAssistant, drive: SimDrive) -> None:
    """Passes the length check of the QR text, but holds no key."""
    body = bytes(300)
    der = b"\x30\x82" + len(body).to_bytes(2) + body
    broken = QrText.parse(drive.qr_text()).prefix + base64.b64encode(der).decode()
    flow_id = await _to_pairing(hass)
    result = await _enter(hass, flow_id, broken)
    assert result["errors"] == {"base": "qr_invalid"}
    assert drive.connections == 0


async def test_unexpected_error_keeps_the_form(hass: HomeAssistant, drive: SimDrive) -> None:
    flow_id = await _to_pairing(hass)
    with patch("custom_components.garage_door_ble.config_flow.async_register", side_effect=RuntimeError("boom")):
        result = await _enter(hass, flow_id, drive.qr_text())
    assert result["errors"] == {"base": "unknown"}


async def test_serial_numbers_of_a_mismatch_stay_private(hass: HomeAssistant, drive: SimDrive, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    flow_id = await _to_pairing(hass, _window(serial=12345))
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["errors"] == {"base": "qr_wrong_drive"}
    assert result["description_placeholders"]["error"] == ""
    assert str(SERIAL_V2) not in caplog.text
    assert "12345" not in caplog.text
