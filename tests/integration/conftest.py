"""Shared fixtures: advertisement payloads and a ready config entry."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import TypedDict, Unpack
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.components.bluetooth.api import _get_manager
from homeassistant.core import HomeAssistant, State
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.syrupy import HomeAssistantSnapshotExtension
from syrupy.assertion import SnapshotAssertion

from custom_components.garage_door_ble.const import (
    CONF_PRODUCT_CLASS,
    CONF_PRODUCT_ID,
    CONF_PRODUCT_NAME,
    CONF_QR_PREFIX,
    CONF_ROOT_ID,
    CONF_ROOT_KEY,
    CONF_SERIAL_NO,
    DOMAIN,
    MANUFACTURER_ID,
)

EVIDENCE_MARKERS = ("observed", "decided", "assumed")
# The door's behaviour: each test says where its expectation comes from (AGENTS.md).
EVIDENCE_REQUIRED = ("test_door.py", "test_init.py", "test_recordings.py")


def evidence_problems(items: list[pytest.Item]) -> list[str]:
    """Tests in EVIDENCE_REQUIRED without exactly one evidence marker with a non-empty source."""
    problems = []
    for item in items:
        if item.path.name not in EVIDENCE_REQUIRED:
            continue
        markers = [m for m in item.iter_markers() if m.name in EVIDENCE_MARKERS]
        if len(markers) != 1 or not (markers[0].args and str(markers[0].args[0]).strip()):
            problems.append(item.nodeid)
    return problems


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if problems := evidence_problems(items):
        raise pytest.UsageError(
            "Each of these tests needs exactly one of "
            + ", ".join(EVIDENCE_MARKERS)
            + "('<source>'), see AGENTS.md:\n  "
            + "\n  ".join(problems)
        )


ADDRESS = "AA:BB:CC:DD:EE:01"
OTHER_ADDRESS = "AA:BB:CC:DD:EE:FF"
THIRD_ADDRESS = "AA:BB:CC:DD:EE:03"
SERIAL = 302626026414510307
ROOT_KEY = bytes(range(32))


def full_payload(
    position: float = 0.0,
    moving: bool = False,
    low_battery: bool = False,
    serial: int = SERIAL,
    status_bit6: bool = False,
) -> bytes:
    """Both advertisement packets back to back (without the company id), laid out
    like hoermoles-ble's own test vectors: [product_id][product_class][status]
    [product_data(13)][serial(8)] - product_class 2 = Supramatic."""
    data = bytearray(25)
    data[0] = 2  # product_id
    data[1] = 2  # product_class
    data[2] = 0b00001101 | (0b01000000 if moving else 0) | (0b00100000 if status_bit6 else 0)
    data[3] = 0b00000100 if low_battery else 0
    data[7] = int(position * 2)
    data[15:23] = serial.to_bytes(8, "little")
    return bytes(data)


class Packet(TypedDict, total=False):
    position: float
    moving: bool
    low_battery: bool
    serial: int
    status_bit6: bool


def short_packet(**kwargs: Unpack[Packet]) -> bytes:
    return full_payload(**kwargs)[:6]


def long_packet(**kwargs: Unpack[Packet]) -> bytes:
    return full_payload(**kwargs)[6:23]


def service_info(payload: bytes, address: str = ADDRESS, rssi: int = -60) -> BluetoothServiceInfoBleak:
    from bleak.backends.device import BLEDevice
    from bleak.backends.scanner import AdvertisementData

    manufacturer_data = {MANUFACTURER_ID: payload}
    return BluetoothServiceInfoBleak(
        name="Hoermann",
        address=address,
        rssi=rssi,
        manufacturer_data=manufacturer_data,
        service_data={},
        service_uuids=[],
        source="local",
        device=BLEDevice(address, "Hoermann", None),
        advertisement=AdvertisementData(
            local_name="Hoermann",
            manufacturer_data=manufacturer_data,
            service_data={},
            service_uuids=[],
            tx_power=None,
            rssi=rssi,
            platform_data=(),
        ),
        connectable=True,
        time=time.monotonic(),
        tx_power=None,
        raw=None,
    )


def inject(hass: HomeAssistant, payload: bytes, address: str = ADDRESS) -> None:
    _get_manager(hass).scanner_adv_received(service_info(payload, address))


KEY_DATA = {
    CONF_ROOT_ID: 7,
    CONF_ROOT_KEY: ROOT_KEY.hex(),
    CONF_QR_PREFIX: "0102",
    CONF_PRODUCT_CLASS: 2,
    CONF_PRODUCT_ID: 2,
    CONF_PRODUCT_NAME: "Supramatic Serie 4",
    CONF_SERIAL_NO: str(SERIAL),
}


def state_of(hass: HomeAssistant, entity_id: str) -> State:
    """The entity's state, which the test expects to exist."""
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None, mock_bluetooth: None) -> None:
    """Load the integration from custom_components with Bluetooth mocked out."""


@pytest.fixture
def snapshot(snapshot: SnapshotAssertion) -> SnapshotAssertion:
    """Snapshots in `snapshots/`, registry entries as Home Assistant shows them.

    The Home Assistant plugin overrides syrupy's `snapshot` only when pytest happens
    to register it after syrupy; a conftest fixture always wins.
    """
    return snapshot.use_extension(HomeAssistantSnapshotExtension)


@pytest.fixture(autouse=True)
def config_dir(hass: HomeAssistant, tmp_path: Path) -> Path:
    """A config dir of the test's own: setup writes the blueprint into it."""
    hass.config.config_dir = str(tmp_path)
    return tmp_path


@pytest.fixture(autouse=True)
def active_scan() -> Iterator[AsyncMock]:
    """The on-demand active scan; the real one would wait for its whole window."""
    with patch("custom_components.garage_door_ble.scan.async_request_active_scan") as mock:
        yield mock


@pytest.fixture
def entry_with_key(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, title="Garage", data=dict(KEY_DATA))
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def entry_sensors_only(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, title="Garage", data={})
    entry.add_to_hass(hass)
    return entry
