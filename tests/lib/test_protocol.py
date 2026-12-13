"""Tests for custom_components.garage_door_ble.drive_lib.protocol - pure byte-framing logic, no BLE/crypto deps."""

from __future__ import annotations

import hashlib
import hmac
import struct

import pytest

from custom_components.garage_door_ble.drive_lib import protocol as p
from custom_components.garage_door_ble.drive_lib.advertisement import AdvertisementInfo

from .qr_texts import PREFIX_V2, PREFIX_V3, SERIAL_V2, SERIAL_V3, fake_der, qr_text

# --- QR text ------------------------------------------------------------------


def test_qr_text_version_2() -> None:
    qr = p.QrText.parse(qr_text(PREFIX_V2))
    assert len(qr.prefix) == 29
    assert (qr.version, qr.product_class, qr.product_id) == (2, 2, 1)
    assert qr.serial_no == SERIAL_V2
    assert qr.public_key_der == fake_der()


def test_qr_text_version_3() -> None:
    qr = p.QrText.parse(qr_text(PREFIX_V3))
    assert len(qr.prefix) == 31
    assert (qr.version, qr.product_class, qr.product_id) == (3, 2, 2)
    assert qr.serial_no == SERIAL_V3
    assert qr.public_key_der == fake_der()


def test_qr_text_product_is_hex() -> None:
    qr = p.QrText.parse(qr_text("022345000" + "0" * 20))
    assert (qr.product_class, qr.product_id) == (0x23, 0x45)


def test_qr_text_ignores_whitespace() -> None:
    text = qr_text(PREFIX_V2)
    assert p.QrText.parse(f"  {text[:40]}\n{text[40:]}\r\n") == p.QrText.parse(text)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "must start with digits"),
        ("https://example.com", "must start with digits"),
        (qr_text("01" + PREFIX_V2[2:]), "version 1 is not supported"),
        (qr_text(PREFIX_V2[:-1]), "starts with 29 digits, found 28"),
        (qr_text(PREFIX_V3 + "0"), "starts with 31 digits, found 32"),
        (PREFIX_V2, "damaged or incomplete"),
        (PREFIX_V2 + "MII!", "damaged or incomplete"),
        (qr_text(PREFIX_V2)[:-4], "damaged or incomplete"),  # cut off, still valid base64
        (qr_text(PREFIX_V2, b"plain"), "damaged or incomplete"),
    ],
)
def test_qr_text_format_errors(text: str, message: str) -> None:
    with pytest.raises(p.QrFormatError, match=message) as err:
        p.QrText.parse(text)
    assert str(SERIAL_V2) not in str(err.value)


@pytest.mark.parametrize(("prefix", "serial"), [(PREFIX_V2, SERIAL_V2), (PREFIX_V3, SERIAL_V3)])
def test_qr_text_matches_the_serial_of_the_long_advertisement_packet(prefix: str, serial: int) -> None:
    long_packet = bytes(9) + serial.to_bytes(8, "little")
    drive = AdvertisementInfo.from_scan("AA:BB:CC:DD:EE:FF", -60, [long_packet])
    assert drive.serial_no is not None
    qr = p.QrText.parse(qr_text(prefix))
    qr.ensure_matches(drive.serial_no)
    with pytest.raises(p.QrSerialMismatch) as err:
        qr.ensure_matches(drive.serial_no + 1)
    assert err.value.drive_serial_no == serial + 1


# --- basic byte helpers -------------------------------------------------------


def test_xor_bytes() -> None:
    assert p.xor_bytes(b"\x00\xff\x0f", b"\xff\xff\x00") == b"\xff\x00\x0f"


def test_chunk_exact_multiple() -> None:
    data = bytes(range(40))
    chunks = list(p.chunk(data, size=20))
    assert chunks == [data[0:20], data[20:40]]


def test_chunk_with_remainder() -> None:
    data = bytes(range(25))
    chunks = list(p.chunk(data, size=20))
    assert chunks == [data[0:20], data[20:25]]


def test_chunk_default_size_matches_gatt_chunk_size() -> None:
    data = bytes(range(45))
    chunks = list(p.chunk(data))
    assert all(len(c) <= p.GATT_WRITE_CHUNK_SIZE for c in chunks)
    assert b"".join(chunks) == data


# --- registration frames ------------------------------------------------------


def test_build_registration_frame_envelope() -> None:
    encrypted = b"\x01" * 256
    frame = p.build_registration_frame(encrypted)
    assert frame[0] == p.ROUTING_ENCRYPTED
    declared_len = struct.unpack_from("<H", frame, 1)[0]
    assert declared_len == len(encrypted) + 3
    assert frame[3:] == encrypted


def test_derive_root_key_is_xor() -> None:
    register_key = bytes(range(32))
    device_wire_value = bytes(reversed(range(32)))
    root_key = p.derive_root_key(register_key, device_wire_value)
    assert root_key == p.xor_bytes(device_wire_value, register_key)
    # XOR is its own inverse
    assert p.xor_bytes(root_key, register_key) == device_wire_value


def test_build_register_root_frame_structure_and_hmac() -> None:
    register_key = bytes(range(32))
    challenge = bytes(range(8))
    frame = p.build_register_root_frame(register_key, challenge, username="Bob")

    assert frame[0] == p.ROUTING_SIGNED
    body = frame[3:]
    root_id, command_id, length_field = struct.unpack_from("<HHH", body, 0)
    assert root_id == 0
    assert command_id == p.REGISTER_ROOT_COMMAND_ID
    assert length_field == len(body)

    payload = body[6 : -p.SIZE_SIGNATURE]
    signature = body[-p.SIZE_SIGNATURE :]
    message = body[: -p.SIZE_SIGNATURE]
    expected_signature = hmac.new(register_key, message + challenge, hashlib.sha256).digest()
    assert signature == expected_signature

    assert payload[0:1] == b"\x00"  # UserID always 0
    username_bytes = payload[1 : 1 + p.SIZE_USER_NAME]
    assert username_bytes == b"Bob" + b"\x00" * (p.SIZE_USER_NAME - 3)


def test_build_register_root_frame_truncates_long_username() -> None:
    frame = p.build_register_root_frame(bytes(32), bytes(8), username="x" * 100)
    payload = frame[3:][6 : -p.SIZE_SIGNATURE]
    username_bytes = payload[1 : 1 + p.SIZE_USER_NAME]
    assert len(username_bytes) == p.SIZE_USER_NAME
    assert username_bytes == b"x" * p.SIZE_USER_NAME


# --- channel switching ---------------------------------------------------------


def test_build_switch_relais_frame_structure_and_hmac() -> None:
    root_key = bytes(range(32))
    challenge = bytes(range(8))
    frame = p.build_switch_relais_frame(root_id=7, channel=1, root_key=root_key, challenge=challenge, now=12345)

    assert frame[0] == p.ROUTING_SIGNED
    body = frame[3:]
    root_id, command_id, length_field = struct.unpack_from("<HHH", body, 0)
    assert root_id == 7
    assert command_id == p.CHANNEL_COMMAND_ID[1]
    assert length_field == len(body)

    payload = body[6 : -p.SIZE_SIGNATURE]
    assert struct.unpack("<Q", payload)[0] == 12345

    message = body[: -p.SIZE_SIGNATURE]
    signature = body[-p.SIZE_SIGNATURE :]
    assert signature == hmac.new(root_key, message + challenge, hashlib.sha256).digest()


def test_build_switch_relais_frame_rejects_invalid_channel() -> None:
    with pytest.raises(ValueError, match="channel must be 1..6"):
        p.build_switch_relais_frame(1, channel=7, root_key=bytes(32), challenge=bytes(8))


def test_channel_command_id_covers_1_through_6() -> None:
    assert {n: 0x10 + n for n in range(1, 7)} == p.CHANNEL_COMMAND_ID


def test_gate_actions_map_to_expected_channels() -> None:
    assert p.GATE_ACTIONS == {
        "impulse": 1,
        "light": 2,
        "partial": 3,
        "open": 4,
        "close": 5,
        "ventilation": 6,
    }


# --- NotificationReassembler ---------------------------------------------------


def _make_envelope(io_id: int, payload: bytes) -> bytes:
    return bytes([io_id]) + struct.pack("<H", len(payload) + 3) + payload


def test_reassembler_single_message_in_one_feed() -> None:
    reassembler = p.NotificationReassembler()
    payload = b"hello world"
    data = _make_envelope(p.ROUTING_SIGNED, payload)
    results = reassembler.feed(data)
    assert results == [(p.ROUTING_SIGNED, payload)]


def test_reassembler_message_split_across_feeds() -> None:
    reassembler = p.NotificationReassembler()
    payload = b"0123456789"
    data = _make_envelope(p.ROUTING_SIGNED, payload)
    first, second = data[:5], data[5:]

    assert reassembler.feed(first) == []
    assert reassembler.feed(second) == [(p.ROUTING_SIGNED, payload)]


def test_reassembler_multiple_messages_in_one_feed() -> None:
    reassembler = p.NotificationReassembler()
    msg1 = _make_envelope(p.ROUTING_SIGNED, b"aaa")
    msg2 = _make_envelope(p.ROUTING_ENCRYPTED, b"bb")
    results = reassembler.feed(msg1 + msg2)
    assert results == [(p.ROUTING_SIGNED, b"aaa"), (p.ROUTING_ENCRYPTED, b"bb")]


def test_reassembler_discards_invalid_io_id() -> None:
    reassembler = p.NotificationReassembler()
    garbage = bytes([0xFF]) + struct.pack("<H", 10) + b"\x00" * 7
    assert reassembler.feed(garbage) == []


def test_reassembler_discards_short_trailing_header() -> None:
    reassembler = p.NotificationReassembler()
    msg = _make_envelope(p.ROUTING_SIGNED, b"ok")
    trailing_padding = b"\xff\xff"  # < 3 bytes, not a full header
    assert reassembler.feed(msg + trailing_padding) == [(p.ROUTING_SIGNED, b"ok")]


# --- ParsedSignedNotification ---------------------------------------------------


def _make_signed_payload(challenge: bytes, notif_type: int, rest: bytes) -> bytes:
    return challenge + struct.pack("<H", notif_type) + b"\x00\x00" + rest


def test_parsed_signed_notification_too_short_raises() -> None:
    with pytest.raises(ValueError, match="too short"):
        p.ParsedSignedNotification.parse(b"\x00" * 5)


@pytest.mark.parametrize(
    ("notif_type", "rest"),
    [
        (p.NOTIF_ROOT_KEY, struct.pack("<H", 42) + bytes(31)),  # root key one byte short
        (p.NOTIF_PROPERTIES_LIST, bytes([2, 5]) + struct.pack("<h", 1)),  # second entry missing
        (p.NOTIF_PROPERTIES_LIST_END, bytes([1, 5, 0])),
        (p.NOTIF_LOG, bytes([0, 9, 1])),  # timestamp cut off
        (p.NOTIF_LOG_END, bytes([4, 9]) + struct.pack("<I", 1) + b"\x01"),  # data shorter than announced
        (p.NOTIF_SERVICE_DATA, bytes([1]) + struct.pack("<I", 43)),  # service type missing
        (p.NOTIF_SERVICE_DATA_END, bytes([2]) + struct.pack("<I", 43) + bytes([1])),
    ],
)
def test_parsed_signed_notification_truncated_raises_value_error(notif_type: int, rest: bytes) -> None:
    """A garbled notification must be dropped (ValueError), not escape as
    IndexError/struct.error from the notify callback."""
    with pytest.raises(ValueError, match="truncated"):
        p.ParsedSignedNotification.parse(_make_signed_payload(bytes(8), notif_type, rest))


def test_parsed_signed_notification_enabled_has_no_extras() -> None:
    challenge = bytes(range(8))
    payload = _make_signed_payload(challenge, p.NOTIF_ENABLED, b"")
    notif = p.ParsedSignedNotification.parse(payload)
    assert notif.challenge == challenge
    assert notif.notif_type == p.NOTIF_ENABLED
    assert notif.root_id is None
    assert notif.root_key_wire is None
    assert notif.properties is None
    assert notif.log_entry is None
    assert notif.service_data is None


def test_parsed_signed_notification_root_key() -> None:
    challenge = bytes(range(8))
    root_key_wire = bytes(range(32))
    rest = struct.pack("<H", 42) + root_key_wire
    payload = _make_signed_payload(challenge, p.NOTIF_ROOT_KEY, rest)
    notif = p.ParsedSignedNotification.parse(payload)
    assert notif.root_id == 42
    assert notif.root_key_wire == root_key_wire


def test_parsed_signed_notification_properties_list() -> None:
    challenge = bytes(range(8))
    rest = bytes([1]) + bytes([5]) + struct.pack("<h", -3)
    payload = _make_signed_payload(challenge, p.NOTIF_PROPERTIES_LIST, rest)
    notif = p.ParsedSignedNotification.parse(payload)
    assert notif.properties == [(5, -3)]


def test_parsed_signed_notification_log() -> None:
    challenge = bytes(range(8))
    rest = bytes([2, 9]) + struct.pack("<I", 100) + b"\x01\x02"
    payload = _make_signed_payload(challenge, p.NOTIF_LOG, rest)
    notif = p.ParsedSignedNotification.parse(payload)
    assert notif.log_entry == (9, 100, b"\x01\x02")


def test_parsed_signed_notification_service_data() -> None:
    challenge = bytes(range(8))
    rest = bytes([1]) + struct.pack("<I", 43) + bytes([1])
    payload = _make_signed_payload(challenge, p.NOTIF_SERVICE_DATA, rest)
    notif = p.ParsedSignedNotification.parse(payload)
    assert notif.service_data == [(1, 43)]


# --- properties frames ---------------------------------------------------------


def test_build_get_properties_frame_zero_length_payload() -> None:
    frame = p.build_get_properties_frame(1, bytes(32), bytes(8))
    body = frame[3:]
    _, command_id, length_field = struct.unpack_from("<HHH", body, 0)
    assert command_id == p.GET_PROPERTIES_COMMAND_ID
    assert length_field == 6 + p.SIZE_SIGNATURE  # zero payload


def test_build_get_selected_properties_frame_pads_to_four() -> None:
    frame = p.build_get_selected_properties_frame(1, [5, 6], bytes(32), bytes(8))
    body = frame[3:]
    payload = body[6 : -p.SIZE_SIGNATURE]
    assert payload == bytes([5, 6, 0xFF, 0xFF])


def test_build_get_selected_properties_frame_exactly_four_no_padding() -> None:
    frame = p.build_get_selected_properties_frame(1, [1, 2, 3, 4], bytes(32), bytes(8))
    body = frame[3:]
    payload = body[6 : -p.SIZE_SIGNATURE]
    assert payload == bytes([1, 2, 3, 4])


@pytest.mark.parametrize("groups", [[], [1, 2, 3, 4, 5]])
def test_build_get_selected_properties_frame_rejects_bad_length(groups: list[int]) -> None:
    with pytest.raises(ValueError, match="1..4 entries"):
        p.build_get_selected_properties_frame(1, groups, bytes(32), bytes(8))


def test_batch_menu_groups_splits_at_four() -> None:
    batches = p.batch_menu_groups_for_selected_properties([1, 2, 3, 4, 5])
    assert batches == [[1, 2, 3, 4], [5]]


def test_batch_menu_groups_splits_at_100_boundary() -> None:
    batches = p.batch_menu_groups_for_selected_properties([101, 39])
    assert batches == [[39], [101]]


def test_batch_menu_groups_sorts_input() -> None:
    batches = p.batch_menu_groups_for_selected_properties([50, 10, 30])
    assert batches == [[10, 30, 50]]


def test_batch_menu_groups_boundary_and_four_together() -> None:
    # 5 groups below 100 (splits at 4) then 2 groups >= 100 (own batch, also
    # split at 4 if there were more than 4 of them)
    groups = [1, 2, 3, 4, 5, 101, 102]
    batches = p.batch_menu_groups_for_selected_properties(groups)
    assert batches == [[1, 2, 3, 4], [5], [101, 102]]


def test_build_set_properties_frame_payload_format() -> None:
    frame = p.build_set_properties_frame(1, [(5, -3), (6, 100)], bytes(32), bytes(8))
    body = frame[3:]
    payload = body[6 : -p.SIZE_SIGNATURE]
    assert payload[0] == 2
    assert payload[1] == 5
    assert struct.unpack_from("<h", payload, 2)[0] == -3
    assert payload[4] == 6
    assert struct.unpack_from("<h", payload, 5)[0] == 100


def test_build_set_properties_frame_rejects_empty() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        p.build_set_properties_frame(1, [], bytes(32), bytes(8))


def test_parse_properties_list_payload_roundtrip() -> None:
    frame = p.build_set_properties_frame(1, [(5, -3), (6, 100)], bytes(32), bytes(8))
    body = frame[3:]
    payload = body[6 : -p.SIZE_SIGNATURE]
    assert p.parse_properties_list_payload(payload) == [(5, -3), (6, 100)]


def test_parse_properties_list_payload_empty() -> None:
    assert p.parse_properties_list_payload(b"") == []


# --- log / service-data frames --------------------------------------------------


def test_build_get_log_frame_zero_length_payload() -> None:
    frame = p.build_get_log_frame(1, bytes(32), bytes(8))
    body = frame[3:]
    _, command_id, length_field = struct.unpack_from("<HHH", body, 0)
    assert command_id == p.GET_LOG_COMMAND_ID
    assert length_field == 6 + p.SIZE_SIGNATURE


def test_build_read_service_data_frame_zero_length_payload() -> None:
    frame = p.build_read_service_data_frame(1, bytes(32), bytes(8))
    body = frame[3:]
    _, command_id, length_field = struct.unpack_from("<HHH", body, 0)
    assert command_id == p.READ_SERVICE_DATA_COMMAND_ID
    assert length_field == 6 + p.SIZE_SIGNATURE


def test_parse_log_entry_payload_roundtrip() -> None:
    data = b"\x01\x02\x03"
    payload = bytes([len(data), 9]) + struct.pack("<I", 12345) + data
    assert p.parse_log_entry_payload(payload) == (9, 12345, data)


def test_parse_log_entry_payload_empty_returns_none() -> None:
    assert p.parse_log_entry_payload(b"") is None


def test_parse_service_data_payload_roundtrip() -> None:
    payload = bytes([2]) + struct.pack("<I", 43) + bytes([1]) + struct.pack("<I", 99) + bytes([0])
    assert p.parse_service_data_payload(payload) == [(1, 43), (0, 99)]


@pytest.mark.parametrize("payload", [b"", bytes([0])])
def test_parse_service_data_payload_empty_returns_empty_list(payload: bytes) -> None:
    assert p.parse_service_data_payload(payload) == []
