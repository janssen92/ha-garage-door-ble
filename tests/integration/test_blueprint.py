"""The integration puts its blueprint into the config itself, updates it and keeps the user's changes."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.garage_door_ble.blueprint import (
    BUNDLED,
    STORAGE_KEY,
    BlueprintAction,
    blueprint_action,
    installed_path,
)
from custom_components.garage_door_ble.const import DOMAIN

OLD = b"blueprint: {name: old}\n"
OURS = BUNDLED.read_bytes()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.mark.decided("README: Notifications - installed by the integration, own changes kept")
@pytest.mark.parametrize(
    ("current", "written", "action"),
    [
        (None, None, BlueprintAction.WRITE),  # not there yet
        (None, sha(OLD), BlueprintAction.WRITE),  # the user deleted it: put it back
        (OURS, None, BlueprintAction.REMEMBER),  # same content, e.g. copied by hand
        (OURS, sha(OURS), BlueprintAction.KEEP),
        (OLD, sha(OLD), BlueprintAction.WRITE),  # an older version of ours, unchanged: update
        (OLD, sha(b"something else"), BlueprintAction.KEEP),  # changed by the user
        (OLD, None, BlueprintAction.KEEP),  # not ours
    ],
)
def test_blueprint_action(current: bytes | None, written: str | None, action: BlueprintAction) -> None:
    assert blueprint_action(current, OURS, written) is action


async def _setup(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()


async def test_installed_on_setup(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    await _setup(hass)
    path = installed_path(hass)
    assert path == Path(hass.config.config_dir, "blueprints", "automation", DOMAIN, BUNDLED.name)
    assert path.read_bytes() == OURS
    assert hass_storage[STORAGE_KEY]["data"] == {"sha256": sha(OURS)}


async def test_an_older_unchanged_version_is_updated(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    path = installed_path(hass)
    path.parent.mkdir(parents=True)
    path.write_bytes(OLD)
    hass_storage[STORAGE_KEY] = {"version": 1, "key": STORAGE_KEY, "data": {"sha256": sha(OLD)}}
    await _setup(hass)
    assert path.read_bytes() == OURS
    assert hass_storage[STORAGE_KEY]["data"] == {"sha256": sha(OURS)}


async def test_a_changed_blueprint_is_kept(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    path = installed_path(hass)
    path.parent.mkdir(parents=True)
    path.write_bytes(OLD)
    hass_storage[STORAGE_KEY] = {"version": 1, "key": STORAGE_KEY, "data": {"sha256": sha(b"what we wrote")}}
    await _setup(hass)
    assert path.read_bytes() == OLD


async def test_an_update_reloads_the_automations(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    """Automations from the blueprint get the new version without a second restart."""
    hass.config.components.add("automation")
    reload = async_mock_service(hass, "automation", "reload")
    path = installed_path(hass)
    path.parent.mkdir(parents=True)
    path.write_bytes(OLD)
    hass_storage[STORAGE_KEY] = {"version": 1, "key": STORAGE_KEY, "data": {"sha256": sha(OLD)}}
    await _setup(hass)
    assert len(reload) == 1


async def test_no_reload_when_nothing_changed(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    hass.config.components.add("automation")
    reload = async_mock_service(hass, "automation", "reload")
    path = installed_path(hass)
    path.parent.mkdir(parents=True)
    path.write_bytes(OURS)
    await _setup(hass)
    assert reload == []
    assert hass_storage[STORAGE_KEY]["data"] == {"sha256": sha(OURS)}
