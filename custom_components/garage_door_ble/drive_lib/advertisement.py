"""
Passive parsing of the Hoermann BlueSecur BLE advertisement (Manufacturer Specific Data,
Company ID 0x07B4 = 1972) - provides status info WITHOUT a connection and
WITHOUT a root key.

Reconstructed from SAL.BlueConnect.API.Devices.Info.DeviceData (BLEAdvertisementData.cs,
BlueSecurAdvertisementService.cs, ServiceProduct.cs, product-specific *AdvertisementService.cs)
and checked against real drives.

Status bit 6 (0x20) is named AdminsCanBeTeached in the app and was read as "the
drive accepts a new pairing". Upstream saw it flip from False to True after a
Bluetooth reset, but paired drives were seen sending it for days on end, also
while they refused a pairing - so its meaning is unclear and nothing relies on
it: `status_bit6`.

Important quirk: the device sends the content for Company ID 1972 across two
different, alternating manufacturer-data packets (6 and 17 bytes on our test
device). Only the 2-byte company ID + both payloads concatenated (shortest
first) yields the byte sequence expected by the original parser -
`combine_manufacturer_payloads()` reproduces that. `scan_devices()` in
discovery.py therefore collects over the entire scan window.

Which packet a *resting* drive keeps sending depends on how it is scanned: an
active scan (the long packet comes as scan response) was observed seeing ONLY
the long packet for minutes, a passive scanner (e.g. a Bluetooth proxy) ONLY the
short status packet; both show up around activity. So "scan longer" does not
help at rest, and `from_scan()` parses a lone packet as far as it goes: the long
one for the serial and - for product_class 2 - position and maintenance flag
(see `_parse_long_packet_only` and LONG_PACKET_MIN_LEN), the short one for the
product and the status flags (`_parse_status_packet_only`).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

# Bluetooth SIG company identifier of Hoermann: the drive's advertisement carries its
# status as manufacturer data under this id.
COMPANY_ID = 0x07B4

# SAL.BlueConnect.API.Devices.Info.DeviceData.DeviceService.ProductType, incomplete
# (only the mappings visible in the decompiled BLEAdvertisementData.cs)
PRODUCT_TYPE_NAMES = {
    (1, None): "HET",
    (2, 1): "Supramatic Serie 4",
    (2, 2): "Supramatic Serie 4",
    (2, 17): "Rollmatic 2",
    (2, 33): "SilentDrive 2",
    (2, 49): "Supramatic 4 H4",
    (3, 1): "ST560",
    (3, 2): "ST560",
    (3, 8): "ST560",
    (3, 40): "ST560",
    (3, 17): "ST560 Dockleveller",
    (3, 33): "ST545",
}


# The BlueSecur advertisement is split across a short and a long manufacturer
# packet (see the module docstring). On every device verified so far (Supramatic
# S4, product_class 2) the long packet is 17 bytes: it carries product_data[4:]
# plus the 8-byte serial number, while the short (6-byte) packet carries
# product_id/class, the status byte and product_data[0:4]. A resting drive may
# send only one of the two (see the module docstring), so this is the minimum
# length at which a lone packet is taken for the long one.
LONG_PACKET_MIN_LEN = 17
# product_id, product_class, the status byte and product_data[1]: enough for the
# status flags.
STATUS_PACKET_MIN_LEN = 4


def _bit(b: int, position: int) -> bool:
    """DeviceData.GetBitFromByte: position is 1-indexed (1 = LSB)."""
    return (b & (1 << (position - 1))) != 0


def _latest_per_length(payloads: list[bytes]) -> list[bytes]:
    """The drive alternates between a short and a long packet. If a status flag or
    the position changes during a scan there is more than one version of either;
    only the last one counts (`payloads` is in the order they were last seen)."""
    return list({len(p): p for p in payloads}.values())


def combine_manufacturer_payloads(payloads: list[bytes]) -> bytes:
    """2-byte company ID (LE) + the payloads seen, shortest first - see module
    docstring. With only one payload seen, only that one is used; the length
    then usually isn't enough for the full parser (>=17 bytes needed, see
    AdvertisementInfo.parse_error)."""
    ordered = sorted(_latest_per_length(payloads), key=len)
    return COMPANY_ID.to_bytes(2, "little") + b"".join(ordered)


@dataclass
class AdvertisementInfo:
    """Everything that can be read purely from the advertisement without a
    root key. Fields stay None if not enough raw data was seen, or the field
    isn't defined for the given product type (see parse_error)."""

    address: str
    rssi: int
    raw_manufacturer_data: list[str]  # hex strings, as seen during the scan

    product_class: int | None = None
    product_id: int | None = None
    product_name: str | None = None
    serial_no: int | None = None
    is_blue_secur: bool | None = None
    clock_time_set: bool | None = None
    protection_active: bool | None = None
    admin_teached: bool | None = None
    status_bit6: bool | None = None  # meaning unclear, see the module docstring

    in_action: bool | None = None
    opening_time: bool | None = None
    warning_time: bool | None = None
    emergency_mode: bool | None = None
    low_battery: bool | None = None
    teached_control: bool | None = None
    vacation_mode: bool | None = None

    relais1_open: bool | None = None
    relais2_open: bool | None = None
    opening_progress_percent: float | None = None
    maintenance_required: bool | None = None

    parse_error: str | None = None

    @classmethod
    def from_scan(
        cls, address: str, rssi: int, payloads: list[bytes], product_class: int | None = None
    ) -> AdvertisementInfo:
        """Parse whatever was captured. With both advertisement packets a full
        parse runs (product info + status flags + position + serial). With only
        one packet - the common case for a resting drive (see module docstring) -
        a partial parse: the long packet gives the serial and, when
        `product_class` is supplied (the long packet doesn't carry it; pass it
        from the device registry), the opening position; the short packet gives
        the product and the status flags."""
        info = cls(address=address, rssi=rssi, raw_manufacturer_data=[p.hex() for p in payloads])
        if not payloads:
            return info
        distinct = _latest_per_length(payloads)
        try:
            if len(distinct) >= 2:
                info._parse(combine_manufacturer_payloads(distinct))
            elif len(distinct[0]) >= LONG_PACKET_MIN_LEN:
                info._parse_long_packet_only(distinct[0], product_class)
            else:
                info._parse_status_packet_only(distinct[0])
        except Exception as exc:  # advertisement parsing must never crash a scan
            info.parse_error = f"{type(exc).__name__}: {exc}"
        return info

    def _parse_long_packet_only(self, packet: bytes, product_class: int | None) -> None:
        """Best-effort parse from a single (long) advertisement packet. Refusing
        outright would leave a resting drive unreadable, since an idle drive sends
        only this packet. The long packet's trailing 8 bytes are the serial number
        (cross-checked live against the QR/registry serial), and for product_class
        2 (Supramatic family) product_data[5]=packet[1] is the position byte and
        product_data[6]=packet[2] the maintenance byte - these live in the long
        packet, whereas the status flags (in_action, low_battery, relais, ...) sit
        in the short packet and stay None until it is seen. product_class cannot be
        read from the long packet alone, so the caller supplies it."""
        # Serial is the last 8 bytes of the combined frame, i.e. of the long packet
        # (see _parse: data[17:25] with a 25-byte combined frame).
        self.serial_no = struct.unpack_from("<Q", packet, len(packet) - 8)[0]
        if product_class == 2:
            self.opening_progress_percent = packet[1] / 2.0
            self.maintenance_required = _bit(packet[2], 1)
        parsed = "serial and position" if product_class == 2 else "serial"
        self.parse_error = (
            f"only the long advertisement packet seen - an idle drive sends just this one; "
            f"{parsed} parsed, but the status flags need the second (status) packet, which "
            "appears mainly around activity"
        )

    def _parse_status_packet_only(self, packet: bytes) -> None:
        """Best-effort parse from the short status packet alone: product and status
        flags; position, maintenance flag and serial are in the long packet."""
        if len(packet) < STATUS_PACKET_MIN_LEN:
            self.parse_error = f"only 1 manufacturer-data packet seen ({len(packet)} bytes), too short to parse"
            return
        self._parse(COMPANY_ID.to_bytes(2, "little") + packet)
        self.parse_error = (
            "only the short status packet seen - position, maintenance flag and serial "
            "need the long packet, which appears mainly around activity"
        )

    def _parse(self, data: bytes) -> None:
        # BLEAdvertisementData.ParseData
        if len(data) < 2 + STATUS_PACKET_MIN_LEN:
            self.parse_error = "not enough raw data for the product and the status flags"
            return
        product_id, product_class = data[2], data[3]
        self.product_class = product_class
        self.product_id = product_id
        self.product_name = PRODUCT_TYPE_NAMES.get((product_class, product_id)) or PRODUCT_TYPE_NAMES.get(
            (product_class, None)
        )

        status_byte = data[4]
        self.is_blue_secur = _bit(status_byte, 1)
        self.clock_time_set = _bit(status_byte, 3)
        self.admin_teached = _bit(status_byte, 4)
        self.protection_active = _bit(status_byte, 5)
        self.status_bit6 = _bit(status_byte, 6)
        self.in_action = _bit(status_byte, 7)
        self.opening_time = _bit(status_byte, 8)

        # BlueSecurAdvertisementService/ServiceProduct receive the same 13 bytes from here on
        product_data = data[4:17]
        b1 = product_data[1]
        self.warning_time = _bit(b1, 1)
        self.emergency_mode = _bit(b1, 2)
        self.low_battery = _bit(b1, 3)
        self.teached_control = not _bit(b1, 7)
        self.vacation_mode = _bit(b1, 8)

        if product_class == 1:
            # HetBlueSecurAdvertisementService.ParseData replaces the ServiceProduct base fields entirely
            self.relais1_open = _bit(product_data[0], 1)
            self.relais2_open = _bit(product_data[0], 2)
        elif product_class == 2 and len(product_data) >= 7:
            # SupramaticBlueSecurAdvertisementService.ParseDeviceDependentData
            self.opening_progress_percent = product_data[5] / 2.0
            self.maintenance_required = _bit(product_data[6], 1)

        # BLEAdvertisementData.ParseData: the serial number follows as a uint64 LE
        # from position 17 (4+13) onward - verified live against the QR code prefix
        # of the same device (see protocol.QrText).
        if len(data) >= 25:
            self.serial_no = struct.unpack_from("<Q", data, 17)[0]
        else:
            self.parse_error = f"only {len(data)} of 25 bytes seen - the fields behind them stay unknown"
