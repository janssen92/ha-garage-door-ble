"""Config flow: finding the drive, pairing against the simulated drive, reconfigure."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from lib.qr_texts import SERIAL_V2, SERIAL_V3
from pytest_homeassistant_custom_component.common import MockConfigEntry
from sim_drive import SimDrive

from custom_components.garage_door_ble import config_flow as config_flow_module
from custom_components.garage_door_ble.config_flow import CONF_QR_TEXT
from custom_components.garage_door_ble.const import (
    CONF_QR_PREFIX,
    CONF_ROOT_ID,
    CONF_ROOT_KEY,
    DOMAIN,
    MANUFACTURER_ID,
)
from custom_components.garage_door_ble.drive_lib import ChallengeMissing
from custom_components.garage_door_ble.drive_lib import client as client_module
from custom_components.garage_door_ble.drive_lib.protocol import QrText

from .conftest import (
    ADDRESS,
    OTHER_ADDRESS,
    THIRD_ADDRESS,
    full_payload,
    inject,
    long_packet,
    service_info,
    short_packet,
)


def _window(serial: int = SERIAL_V2, *, status_bit6: bool = True) -> tuple[bytes, bytes]:
    """The drive's two packets: the long one with the serial number, the short
    one with the status flags. Real paired drives send status bit 6 all the time."""
    return long_packet(serial=serial), short_packet(serial=serial, status_bit6=status_bit6)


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
def no_entry_setup() -> Iterator[MagicMock | AsyncMock]:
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


async def _discover(hass: HomeAssistant, packets: tuple[bytes, ...] = OPEN_WINDOW) -> ConfigFlowResult:
    """Discovery comes with the long packet; the short one is the latest seen."""
    await _advertise(hass, packets)
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(packets[0])
    )


async def _to_pairing(hass: HomeAssistant, packets: tuple[bytes, ...] = OPEN_WINDOW) -> str:
    result = await _discover(hass, packets)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "choose"
    # Sensors only comes first: it is the recommended start, pairing follows on the card.
    assert result["menu_options"] == ["sensors_only", "pair"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "pair"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pair"
    return result["flow_id"]


async def _enter(hass: HomeAssistant, flow_id: str, qr_text: str) -> ConfigFlowResult:
    return await hass.config_entries.flow.async_configure(flow_id, {CONF_QR_TEXT: qr_text})


# -- finding the drive ---------------------------------------------------------


def test_home_assistant_wakes_the_flow_for_the_drives_advertisement() -> None:
    manifest = json.loads((Path(config_flow_module.__file__).parent / "manifest.json").read_text())
    assert [matcher["manufacturer_id"] for matcher in manifest["bluetooth"]] == [MANUFACTURER_ID]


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


@pytest.fixture
def scanners() -> Iterator[MagicMock]:
    """How many Bluetooth adapters/proxies Home Assistant listens with."""
    with patch("custom_components.garage_door_ble.config_flow.async_scanner_count", return_value=1) as mock:
        yield mock


class Listeners:
    """Bluetooth callbacks the flow has registered and not yet cancelled."""

    def __init__(self) -> None:
        self.active = 0


@pytest.fixture(autouse=True)
def listeners() -> Iterator[Listeners]:
    from homeassistant.components.bluetooth import async_register_callback

    tracked = Listeners()

    def register(*args: Any, **kwargs: Any) -> Callable[[], None]:
        cancel = async_register_callback(*args, **kwargs)
        tracked.active += 1

        def _cancel() -> None:
            tracked.active -= 1
            cancel()

        return _cancel

    with patch("custom_components.garage_door_ble.config_flow.async_register_callback", side_effect=register):
        yield tracked


async def _start(hass: HomeAssistant) -> ConfigFlowResult:
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})


async def _identify(hass: HomeAssistant, *, last_trip: bool = False) -> ConfigFlowResult:
    """Both drives idle in range, then the user starts the identification.
    `last_trip`: the last packet Home Assistant saw is a status packet from a trip before."""
    inject(hass, long_packet())
    inject(hass, long_packet(serial=SERIAL_V3), OTHER_ADDRESS)
    if last_trip:
        inject(hass, short_packet(moving=True))
    result = await _start(hass)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "user"
    assert result["description_placeholders"] == {"count": "2"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "identify"})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["progress_action"] == "identify"
    assert result["description_placeholders"] == {"minutes": "2"}
    return result


async def _still_identifying(hass: HomeAssistant, flow_id: str) -> bool:
    await asyncio.sleep(0.1)  # time for the background task to see the advertisements
    await hass.async_block_till_done()
    return hass.config_entries.flow.async_get(flow_id)["step_id"] == "identify"


async def _progress_result(hass: HomeAssistant, flow_id: str) -> ConfigFlowResult:
    """Once the waiting is over (the identification runs in the background)."""
    for _ in range(100):
        if hass.config_entries.flow.async_get(flow_id)["step_id"] != "identify":
            break
        await asyncio.sleep(0.01)
    else:
        pytest.fail("the identification did not end")
    await hass.async_block_till_done()
    return await hass.config_entries.flow.async_configure(flow_id)


async def test_without_bluetooth_the_user_learns_why(hass: HomeAssistant, scanners: MagicMock) -> None:
    scanners.return_value = 0
    result = await _start(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_bluetooth"


async def test_without_the_bluetooth_integration_too(hass: HomeAssistant, scanners: MagicMock) -> None:
    scanners.side_effect = RuntimeError("BluetoothManager has not been set")
    result = await _start(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_bluetooth"


async def test_no_drive_in_range_offers_to_search_again(hass: HomeAssistant, scanners: MagicMock) -> None:
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "none_found"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "none_found"  # still nothing

    inject(hass, long_packet())
    inject(hass, long_packet(serial=SERIAL_V3), OTHER_ADDRESS)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "user"


async def test_moving_the_door_picks_its_drive(hass: HomeAssistant, scanners: MagicMock, listeners: Listeners) -> None:
    result = await _identify(hass)
    inject(hass, short_packet(serial=SERIAL_V3), OTHER_ADDRESS)  # idle: nothing happens
    assert await _still_identifying(hass, result["flow_id"])

    inject(hass, short_packet(serial=SERIAL_V3, moving=True), OTHER_ADDRESS)
    result = await _progress_result(hass, result["flow_id"])
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "choose"
    assert (result["description_placeholders"] or {})["address"] == OTHER_ADDRESS

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "sensors_only"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == OTHER_ADDRESS
    assert result["data"]["serial_no"] == str(SERIAL_V3)
    assert listeners.active == 0


async def test_a_changed_long_packet_alone_counts_as_moving(hass: HomeAssistant, scanners: MagicMock) -> None:
    """The proxy may catch only long packets during a trip; their position changes."""
    result = await _identify(hass)
    inject(hass, long_packet(position=12.5))
    result = await _progress_result(hass, result["flow_id"])
    assert result["step_id"] == "choose"
    assert (result["description_placeholders"] or {})["address"] == ADDRESS


async def test_a_changed_position_counts_as_moving(hass: HomeAssistant, scanners: MagicMock) -> None:
    result = await _identify(hass)
    for position in (0.0, 0.0, 12.5):  # a short packet that missed the moving flag
        inject(hass, short_packet(position=position))
        inject(hass, long_packet(position=position))
    result = await _progress_result(hass, result["flow_id"])
    assert result["step_id"] == "choose"
    assert (result["description_placeholders"] or {})["address"] == ADDRESS


async def test_an_old_moving_flag_does_not_count(
    hass: HomeAssistant, scanners: MagicMock, listeners: Listeners
) -> None:
    """Home Assistant replays the last advertisement to a new listener; it may
    still be from the drive's last trip."""
    result = await _identify(hass, last_trip=True)
    inject(hass, short_packet(serial=SERIAL_V3), OTHER_ADDRESS)
    assert await _still_identifying(hass, result["flow_id"])
    hass.config_entries.flow.async_abort(result["flow_id"])
    await hass.async_block_till_done()
    assert listeners.active == 0


async def test_a_door_already_set_up_is_ignored(
    hass: HomeAssistant, scanners: MagicMock, entry_sensors_only: MockConfigEntry
) -> None:
    inject(hass, long_packet())
    inject(hass, long_packet(serial=SERIAL_V3), OTHER_ADDRESS)
    inject(hass, long_packet(serial=SERIAL_V3), THIRD_ADDRESS)
    result = await _start(hass)
    assert result["description_placeholders"] == {"count": "2"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "identify"})
    inject(hass, short_packet(moving=True))
    assert await _still_identifying(hass, result["flow_id"])
    hass.config_entries.flow.async_abort(result["flow_id"])


async def test_a_door_set_up_while_waiting_is_ignored(hass: HomeAssistant, scanners: MagicMock) -> None:
    """E.g. via its Discovered card in another tab: setting it up again here would
    replace that entry, and with it the Tor-Schlüssel."""
    result = await _identify(hass)
    MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, title="Garage", data={}).add_to_hass(hass)
    inject(hass, short_packet(moving=True))
    assert await _still_identifying(hass, result["flow_id"])

    inject(hass, short_packet(serial=SERIAL_V3, moving=True), OTHER_ADDRESS)
    result = await _progress_result(hass, result["flow_id"])
    assert (result["description_placeholders"] or {})["address"] == OTHER_ADDRESS


async def _not_identified(hass: HomeAssistant) -> ConfigFlowResult:
    with patch("custom_components.garage_door_ble.config_flow.IDENTIFY_TIMEOUT", 0.01):
        result = await _identify(hass)
        result = await _progress_result(hass, result["flow_id"])
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "not_identified"
    assert result["menu_options"] == ["identify", "pick"]
    assert result["description_placeholders"] == {"minutes": "2"}
    return result


async def test_no_movement_offers_another_try_or_the_list(
    hass: HomeAssistant, scanners: MagicMock, listeners: Listeners
) -> None:
    result = await _not_identified(hass)
    assert listeners.active == 0

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "identify"})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    inject(hass, short_packet(moving=True))
    result = await _progress_result(hass, result["flow_id"])
    assert result["step_id"] == "choose"


async def test_the_list_after_no_movement_is_current(hass: HomeAssistant, scanners: MagicMock) -> None:
    result = await _not_identified(hass)
    MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, title="Garage", data={}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "pick"})
    assert result["step_id"] == "pick"
    with pytest.raises(InvalidData):
        await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ADDRESS: OTHER_ADDRESS})
    assert result["step_id"] == "choose"


async def test_the_only_drive_needs_no_identifying(hass: HomeAssistant, scanners: MagicMock) -> None:
    inject(hass, long_packet())
    inject(hass, long_packet(serial=SERIAL_V3), OTHER_ADDRESS)
    MockConfigEntry(domain=DOMAIN, unique_id=OTHER_ADDRESS, title="Garage", data={}).add_to_hass(hass)
    result = await _start(hass)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "choose"
    assert (result["description_placeholders"] or {})["address"] == ADDRESS
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "sensors_only"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == ADDRESS


async def test_the_list_after_all_got_set_up_searches_again(hass: HomeAssistant, scanners: MagicMock) -> None:
    result = await _not_identified(hass)
    for address in (ADDRESS, OTHER_ADDRESS):
        MockConfigEntry(domain=DOMAIN, unique_id=address, title="Garage", data={}).add_to_hass(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "pick"})
    assert result["step_id"] == "none_found"


async def test_pick_from_the_list(hass: HomeAssistant, scanners: MagicMock) -> None:
    inject(hass, long_packet())
    inject(hass, long_packet(serial=SERIAL_V3), OTHER_ADDRESS)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "pick"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "pick"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "choose"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "sensors_only"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_ROOT_KEY not in result["data"]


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


@pytest.mark.parametrize("status_bit6", [False, True])
async def test_status_bit6_does_not_decide_pairing(hass: HomeAssistant, drive: SimDrive, status_bit6: bool) -> None:
    """The app calls the bit "admins can be taught", but drives send it while they
    refuse a pairing - only the drive itself can tell, so it always gets asked."""
    flow_id = await _to_pairing(hass, _window(status_bit6=status_bit6))
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert drive.connections == 1


async def test_drive_does_not_answer(hass: HomeAssistant, drive: SimDrive, monkeypatch: pytest.MonkeyPatch) -> None:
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


async def test_neither_qr_text_nor_key_in_the_log(
    hass: HomeAssistant, drive: SimDrive, caplog: pytest.LogCaptureFixture
) -> None:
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
    flow = await entry_sensors_only.start_reconfigure_flow(hass)
    assert flow["step_id"] == "pair"
    result = await _enter(hass, flow["flow_id"], drive.qr_text())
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
    """Nothing seen yet: the drive gets asked anyway."""
    flow = await entry_sensors_only.start_reconfigure_flow(hass)
    result = await _enter(hass, flow["flow_id"], drive.qr_text())
    assert result["reason"] == "paired"


async def test_root_key_lost_after_registering(hass: HomeAssistant, drive: SimDrive) -> None:
    """The drive handed out a key, the answer never arrived: no cheerful 'try again'."""
    drive.lose_root_key = True
    flow_id = await _to_pairing(hass)
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["errors"] == {"base": "outcome_unknown"}
    assert len(drive.keys) == 1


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


async def test_serial_numbers_of_a_mismatch_stay_private(
    hass: HomeAssistant, drive: SimDrive, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    flow_id = await _to_pairing(hass, _window(serial=12345))
    result = await _enter(hass, flow_id, drive.qr_text())
    assert result["errors"] == {"base": "qr_wrong_drive"}
    assert (result["description_placeholders"] or {})["error"] == ""
    assert str(SERIAL_V2) not in caplog.text
    assert "12345" not in caplog.text
