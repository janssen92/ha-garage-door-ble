"""BLE scan for Hoermann BlueSecur drives - returns AdvertisementInfo objects, with no
connection or root key needed (see advertisement.py)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from bleak import BleakScanner
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData

from .advertisement import COMPANY_ID, AdvertisementInfo
from .devices import load_device_registry
from .protocol import BC_SERVICE


async def scan_devices(
    timeout: float = 8.0,
    adapter: str | None = None,
    config_dir: str | Path | None = None,
    scanner_factory: Callable[..., Any] = BleakScanner,
) -> list[AdvertisementInfo]:
    """Scans for `timeout` seconds for devices advertising the BlueConnect
    service (669a9001-...), collecting all manufacturer-data payloads seen
    (Company ID 1972) for each device found - a single advertisement packet
    usually isn't enough for the full parser (see advertisement.py), so the
    scan runs over an entire time window.

    For any address already in the device registry (see devices.py), the known
    product_class is passed to the parser, so that even a resting drive that only
    emits its long packet still yields its opening position (see
    AdvertisementInfo.from_scan).

    `scanner_factory` replaces BleakScanner for radios other than the local
    adapter (the CLI's BT proxy)."""
    payloads_by_address: dict[str, list[bytes]] = {}
    rssi_by_address: dict[str, int] = {}
    known_classes = {addr.upper(): info.product_class for addr, info in load_device_registry(config_dir).items()}

    def _on_detection(device: BLEDevice, adv_data: AdvertisementData) -> None:
        if BC_SERVICE.lower() not in [u.lower() for u in adv_data.service_uuids]:
            return
        rssi_by_address[device.address] = adv_data.rssi
        payload = adv_data.manufacturer_data.get(COMPANY_ID)
        if payload:
            seen = payloads_by_address.setdefault(device.address, [])
            if payload in seen:
                seen.remove(payload)
            seen.append(payload)  # latest last, see AdvertisementInfo.from_scan
        else:
            payloads_by_address.setdefault(device.address, [])

    scanner = scanner_factory(detection_callback=_on_detection, adapter=adapter)
    await scanner.start()
    try:
        await asyncio.sleep(timeout)
    finally:
        await scanner.stop()

    return [
        AdvertisementInfo.from_scan(
            address, rssi_by_address[address], payloads, product_class=known_classes.get(address.upper())
        )
        for address, payloads in payloads_by_address.items()
    ]
