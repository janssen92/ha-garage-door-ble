"""Bluetooth path: whether a proxy is there at all, and whether it hears the drive."""

from __future__ import annotations

import time

from habluetooth import BaseHaRemoteScanner
from homeassistant.components import bluetooth
from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.garage_door_ble.bluetooth_path import BluetoothPath, Reach, bluetooth_path
from custom_components.garage_door_ble.const import MANUFACTURER_ID

from .conftest import ADDRESS, long_packet, state_of


def test_reach() -> None:
    assert bluetooth_path([], []) == BluetoothPath(Reach.NO_ADAPTER, (), ())
    assert bluetooth_path(["proxy b", "proxy a"], []) == BluetoothPath(Reach.NOT_HEARD, ("proxy a", "proxy b"), ())
    assert bluetooth_path(["proxy a"], ["proxy a"]) == BluetoothPath(Reach.HEARD, ("proxy a",), ("proxy a",))


class _Proxy(BaseHaRemoteScanner):
    def hear(self, payload: bytes) -> None:
        self._async_on_advertisement(
            ADDRESS, -60, "Hoermann", [], {}, {MANUFACTURER_ID: payload}, None, {}, time.monotonic()
        )


def _proxy(hass: HomeAssistant) -> tuple[_Proxy, CALLBACK_TYPE]:
    proxy = _Proxy("AA:BB:CC:DD:EE:01", "garage-proxy", None, True)
    return proxy, bluetooth.async_register_scanner(hass, proxy, connection_slots=3)


def _path_id(hass: HomeAssistant) -> str:
    found = er.async_get(hass).async_get_entity_id("sensor", "garage_door_ble", f"{ADDRESS}_bluetooth_path")
    assert found is not None
    return found


async def test_proxy_coming_hearing_and_going(hass: HomeAssistant, entry_sensors_only: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry_sensors_only.entry_id)
    await hass.async_block_till_done()
    path_id = _path_id(hass)
    assert state_of(hass, path_id).state == "no_adapter"  # the drive is unavailable, the path is not

    proxy, remove = _proxy(hass)
    await hass.async_block_till_done()
    state = state_of(hass, path_id)
    assert state.state == "not_heard"
    assert state.attributes["adapters"] == [proxy.name]
    assert state.attributes["heard_by"] == []

    proxy.hear(long_packet(position=0))
    await hass.async_block_till_done()
    state = state_of(hass, path_id)
    assert state.state == "heard"
    assert state.attributes["heard_by"] == [proxy.name]

    remove()
    await hass.async_block_till_done()
    assert state_of(hass, path_id).state == "no_adapter"


async def test_a_proxy_that_cannot_connect_is_no_path(hass: HomeAssistant, entry_sensors_only: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry_sensors_only.entry_id)
    await hass.async_block_till_done()
    listener = BaseHaRemoteScanner("AA:BB:CC:DD:EE:02", "listener", None, False)
    remove = bluetooth.async_register_scanner(hass, listener)
    await hass.async_block_till_done()
    assert state_of(hass, _path_id(hass)).state == "no_adapter"
    remove()
