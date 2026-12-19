"""Setup, entities fed by advertisements and diagnostics. Commands: test_door.py."""

from __future__ import annotations

from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.garage_door_ble.const import (
    CONF_PRODUCT_CLASS,
    CONF_PRODUCT_NAME,
    CONF_ROOT_KEY,
    CONF_SERIAL_NO,
    DOMAIN,
)

from .conftest import ADDRESS, SERIAL, inject, long_packet, short_packet, state_of

COVER = "cover.garage"
POSITION = "sensor.garage_position"
MOVING = "binary_sensor.garage_moving"
BATTERY = "binary_sensor.garage_battery"
VENTILATION = "button.garage_ventilation_position"
LIGHT = "light.garage_light"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.decided("sensors without pairing")
async def test_sensors_only_entry_has_no_control(hass: HomeAssistant, entry_sensors_only: MockConfigEntry) -> None:
    await _setup(hass, entry_sensors_only)
    assert hass.states.get(POSITION) is not None
    assert hass.states.get(COVER) is None
    assert hass.states.get(VENTILATION) is None
    assert hass.states.get(LIGHT) is None


@pytest.mark.observed("docs/drive.md: Advertisement - two packets, position in the long one")
async def test_long_packet_only_gives_position(hass: HomeAssistant, entry_with_key: MockConfigEntry) -> None:
    await _setup(hass, entry_with_key)
    inject(hass, long_packet(position=40))
    await hass.async_block_till_done()

    assert state_of(hass, POSITION).state == "40.0"
    assert state_of(hass, COVER).state == "open"
    assert state_of(hass, COVER).attributes["current_position"] == 40
    assert state_of(hass, MOVING).state == "off"  # the first position seen is no run
    # status flags need the short packet
    assert state_of(hass, BATTERY).state == STATE_UNKNOWN


@pytest.mark.observed("docs/drive.md: Advertisement - two packets")
async def test_both_packets_learn_product_and_flags(
    hass: HomeAssistant, entry_sensors_only: MockConfigEntry, device_registry: dr.DeviceRegistry
) -> None:
    await _setup(hass, entry_sensors_only)
    inject(hass, short_packet(position=0, low_battery=True))
    inject(hass, long_packet(position=0))
    await hass.async_block_till_done()

    assert state_of(hass, BATTERY).state == "on"
    assert state_of(hass, MOVING).state == "off"
    assert state_of(hass, POSITION).state == "0.0"
    assert entry_sensors_only.data[CONF_PRODUCT_CLASS] == 2
    assert entry_sensors_only.data[CONF_PRODUCT_NAME] == "Supramatic Serie 4"
    assert entry_sensors_only.data[CONF_SERIAL_NO] == str(SERIAL)
    device = device_registry.async_get_device_by_identifier((DOMAIN, ADDRESS), entry_sensors_only.entry_id)
    assert device is not None
    assert device.model == "Supramatic Serie 4"
    assert device.serial_number == str(SERIAL)


@pytest.mark.observed("docs/drive.md: Advertisement - a passive scanner sees only the status packet")
async def test_the_status_packet_alone_gives_the_flags(
    hass: HomeAssistant, entry_sensors_only: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """A passive scanner may see only the status packet of a resting drive."""
    await _setup(hass, entry_sensors_only)
    inject(hass, short_packet(position=0, low_battery=True))
    await hass.async_block_till_done()

    assert state_of(hass, BATTERY).state == "on"
    assert state_of(hass, MOVING).state == "off"
    assert state_of(hass, POSITION).state == "unknown"
    assert entry_sensors_only.data[CONF_PRODUCT_NAME] == "Supramatic Serie 4"

    # Repeated unchanged, the packet is not reported again: its moving flag gets stale.
    freezer.tick(31)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state_of(hass, MOVING).state == "unknown"
    assert state_of(hass, BATTERY).state == "on"


@pytest.mark.observed("docs/drive.md: Advertisement - in_action during a run, positions live")
async def test_moving_from_status_flag_then_position(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    await _setup(hass, entry_with_key)
    inject(hass, short_packet(position=10, moving=True))
    inject(hass, long_packet(position=10))
    await hass.async_block_till_done()
    assert state_of(hass, MOVING).state == "on"

    # The status packet goes stale; position changes still mean movement
    freezer.tick(31)
    inject(hass, long_packet(position=20))
    await hass.async_block_till_done()
    assert state_of(hass, MOVING).state == "on"
    assert state_of(hass, COVER).state == "opening"

    inject(hass, long_packet(position=15))
    await hass.async_block_till_done()
    assert state_of(hass, COVER).state == "closing"

    # Position settled - the drive keeps repeating the identical packet, which
    # Bluetooth does not report again, so the coordinator's timer has to notice.
    freezer.tick(11)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state_of(hass, MOVING).state == "off"
    assert state_of(hass, COVER).state == "open"


@pytest.mark.assumed("a lost moving status packet - not seen yet")
async def test_positions_after_an_idle_status_mean_moving(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """The status packet with the moving flag can get lost; a fresh "idle" must
    not hide a run that the positions show - a second "close" would stop it."""
    await _setup(hass, entry_with_key)
    inject(hass, short_packet(position=100))
    inject(hass, long_packet(position=100))
    inject(hass, long_packet(position=95))  # one change: may be the last packet of a run, or the first
    await hass.async_block_till_done()
    assert state_of(hass, MOVING).state == "unknown"  # no command either way
    inject(hass, long_packet(position=90))
    await hass.async_block_till_done()
    assert state_of(hass, MOVING).state == "on"
    assert state_of(hass, COVER).state == "closing"

    # A new "resting" status packet amid the positions is no end yet (seen live mid-run) ...
    inject(hass, short_packet(position=90))
    await hass.async_block_till_done()
    assert state_of(hass, MOVING).state == "unknown"
    # ... but once the position has settled it counts.
    freezer.tick(11)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state_of(hass, MOVING).state == "off"


@pytest.mark.decided("Home Assistant integration rules")
async def test_unload(hass: HomeAssistant, entry_with_key: MockConfigEntry) -> None:
    await _setup(hass, entry_with_key)
    assert await hass.config_entries.async_unload(entry_with_key.entry_id)
    assert entry_with_key.state is ConfigEntryState.NOT_LOADED


@pytest.mark.decided("SECURITY.md")
async def test_diagnostics_redact_key(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, hass_client: ClientSessionGenerator
) -> None:
    await _setup(hass, entry_with_key)
    inject(hass, long_packet(position=40))
    await hass.async_block_till_done()
    diagnostics: dict[str, Any] = await get_diagnostics_for_config_entry(hass, hass_client, entry_with_key)
    assert diagnostics["entry"]["data"][CONF_ROOT_KEY] == "**REDACTED**"
    for key in ("qr_prefix", "serial_no", "address"):
        assert diagnostics["entry"]["data"].get(key, "**REDACTED**") == "**REDACTED**"
    for key in ("serial_no", "address", "raw_manufacturer_data"):
        assert diagnostics["advertisement"][key] == "**REDACTED**"
    assert diagnostics["has_key"] is True
    assert diagnostics["advertisement"]["opening_progress_percent"] == 40.0


@pytest.mark.observed("docs/drive.md: Advertisement - an idle status packet in the middle of a run")
async def test_an_idle_status_amid_the_positions_is_no_end(
    hass: HomeAssistant, entry_with_key: MockConfigEntry
) -> None:
    """Live: the cover showed "open" for a moment in the middle of runs; then
    the operating data were read - a connection that made the drive drop a stop."""
    await _setup(hass, entry_with_key)
    for position in (100, 96, 92, 88):
        inject(hass, short_packet(position=position, moving=True))
        inject(hass, long_packet(position=position))
    inject(hass, short_packet(position=75, moving=False))
    await hass.async_block_till_done()
    assert state_of(hass, MOVING).state != "off"
    inject(hass, long_packet(position=84))
    inject(hass, long_packet(position=80))
    await hass.async_block_till_done()
    assert state_of(hass, MOVING).state == "on"
    assert state_of(hass, COVER).state == "closing"
