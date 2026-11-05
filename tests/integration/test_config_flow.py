"""Config and options flows."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hoermann_ble.const import CONF_DISCRETE_OPEN_CLOSE, CONF_ROOT_KEY, DOMAIN

from .conftest import ADDRESS, full_payload, service_info


@pytest.fixture(autouse=True)
def no_entry_setup():
    with patch("custom_components.hoermann_ble.async_setup_entry", return_value=True) as mock:
        yield mock


async def test_discovery_creates_sensors_only_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=service_info(full_payload())
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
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
        "custom_components.hoermann_ble.config_flow.async_discovered_service_info",
        return_value=[service_info(full_payload()[:6])],
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_ROOT_KEY not in result["data"]


async def test_user_step_no_devices(hass: HomeAssistant) -> None:
    with patch("custom_components.hoermann_ble.config_flow.async_discovered_service_info", return_value=[]):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


async def test_options(hass: HomeAssistant, entry_with_key: MockConfigEntry) -> None:
    result = await hass.config_entries.options.async_init(entry_with_key.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_DISCRETE_OPEN_CLOSE: True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry_with_key.options == {CONF_DISCRETE_OPEN_CLOSE: True}
