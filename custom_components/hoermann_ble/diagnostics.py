"""Diagnostics - the raw advertisement helps with unknown drive models."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from . import HoermannConfigEntry
from .const import CONF_QR_PREFIX, CONF_ROOT_ID, CONF_ROOT_KEY, CONF_SERIAL_NO

# Diagnostics end up in public issues: no key, nothing that identifies the drive.
TO_REDACT = {CONF_ROOT_KEY, CONF_ROOT_ID, CONF_QR_PREFIX, CONF_SERIAL_NO, CONF_ADDRESS, "raw_manufacturer_data"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: HoermannConfigEntry) -> dict[str, Any]:
    coordinator = entry.runtime_data.coordinator
    return {
        "entry": {"data": async_redact_data(dict(entry.data), TO_REDACT), "options": dict(entry.options)},
        "has_key": entry.runtime_data.door is not None,
        "available": coordinator.available,
        "status_fresh": coordinator.status_fresh,
        "moving": coordinator.moving,
        "advertisement": async_redact_data(asdict(coordinator.info), TO_REDACT) if coordinator.info else None,
    }
