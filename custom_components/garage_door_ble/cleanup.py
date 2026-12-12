"""Leftovers of earlier versions, removed at setup.

Status bit 6 was read as "the drive accepts a new pairing": a binary sensor showed
it and paired drives got a repair. Drives send the bit all the time, also while
they refuse a pairing, so both went (see drive_lib/advertisement.py).
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN


@callback
def async_remove_leftovers(hass: HomeAssistant, entry: ConfigEntry) -> None:
    ir.async_delete_issue(hass, DOMAIN, f"pairing_window_open_{entry.entry_id}")
    registry = er.async_get(hass)
    unique_id = f"{entry.unique_id}_admins_can_be_teached"
    if entity_id := registry.async_get_entity_id(Platform.BINARY_SENSOR, DOMAIN, unique_id):
        registry.async_remove(entity_id)
