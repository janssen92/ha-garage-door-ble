"""The integration puts its blueprint into the config itself, updates it and keeps the user's changes."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_mock_service
from pytest_homeassistant_custom_component.typing import WebSocketGenerator

from custom_components.garage_door_ble.blueprint import (
    BUNDLED,
    STORAGE_KEY,
    BlueprintAction,
    async_install_blueprint,
    blueprint_action,
    blueprint_status,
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
        (OURS, None, BlueprintAction.ADOPT),  # same content, e.g. copied by hand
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
    hass_storage[STORAGE_KEY] = {"version": 1, "key": STORAGE_KEY, "data": {"sha256": sha(OURS)}}
    await _setup(hass)
    assert reload == []


async def test_an_adopted_blueprint_reloads_the_automations(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    """Not recorded can also mean: written, but the reload after it failed."""
    hass.config.components.add("automation")
    reload = async_mock_service(hass, "automation", "reload")
    path = installed_path(hass)
    path.parent.mkdir(parents=True)
    path.write_bytes(OURS)
    await _setup(hass)
    assert len(reload) == 1
    assert hass_storage[STORAGE_KEY]["data"] == {"sha256": sha(OURS)}


@pytest.mark.parametrize(
    ("installed", "written"),
    [
        (OLD, sha(OLD)),  # an update
        (None, sha(OURS)),  # deleted by the user: written back under the same hash
    ],
)
async def test_a_failed_reload_is_tried_again_on_the_next_install(
    hass: HomeAssistant, hass_storage: dict[str, Any], installed: bytes | None, written: str
) -> None:
    hass.config.components.add("automation")

    async def fail(_call: ServiceCall) -> None:
        raise HomeAssistantError("reload failed")

    hass.services.async_register("automation", "reload", fail)
    path = installed_path(hass)
    path.parent.mkdir(parents=True)
    if installed is not None:
        path.write_bytes(installed)
    hass_storage[STORAGE_KEY] = {"version": 1, "key": STORAGE_KEY, "data": {"sha256": written}}
    await _setup(hass)
    assert path.read_bytes() == OURS

    hass.services.async_remove("automation", "reload")
    reloads = async_mock_service(hass, "automation", "reload")
    assert await async_install_blueprint(hass) == "current"
    assert len(reloads) == 1
    assert hass_storage[STORAGE_KEY]["data"] == {"sha256": sha(OURS)}
    assert await async_install_blueprint(hass) == "current"
    assert len(reloads) == 1


@pytest.mark.parametrize(("current", "status"), [(None, "missing"), (OURS, "current"), (OLD, "modified")])
def test_blueprint_status(current: bytes | None, status: str) -> None:
    assert blueprint_status(current, OURS) == status


async def test_the_card_asks_for_the_status_and_installs(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hass_storage: dict[str, Any]
) -> None:
    await _setup(hass)
    path = installed_path(hass)
    path.unlink()
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": f"{DOMAIN}/blueprint"})
    response = await client.receive_json()
    assert response["result"] == {"status": "missing", "path": f"{DOMAIN}/tor_offen.yaml"}
    assert not path.exists()

    await client.send_json_auto_id({"type": f"{DOMAIN}/blueprint", "install": True})
    response = await client.receive_json()
    assert response["result"]["status"] == "current"
    assert path.read_bytes() == OURS


async def test_a_changed_blueprint_is_not_installed_over_from_the_card(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hass_storage: dict[str, Any]
) -> None:
    await _setup(hass)
    path = installed_path(hass)
    path.write_bytes(OLD)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/blueprint", "install": True})
    response = await client.receive_json()
    assert response["result"]["status"] == "modified"
    assert path.read_bytes() == OLD


async def test_only_admins_see_the_blueprint(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, hass_read_only_access_token: str
) -> None:
    await _setup(hass)
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id({"type": f"{DOMAIN}/blueprint", "install": True})
    response = await client.receive_json()
    assert response["success"] is False
    assert response["error"]["code"] == "unauthorized"


async def test_a_restored_blueprint_reloads_the_automations(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    """Automations loaded while it was missing stay broken until a reload."""
    hass.config.components.add("automation")
    reload = async_mock_service(hass, "automation", "reload")
    hass_storage[STORAGE_KEY] = {"version": 1, "key": STORAGE_KEY, "data": {"sha256": sha(OURS)}}
    await _setup(hass)
    assert installed_path(hass).read_bytes() == OURS
    assert len(reload) == 1


@pytest.fixture
def read_only_blueprint(hass: HomeAssistant, hass_storage: dict[str, Any]) -> Iterator[Path]:
    """An older version of ours in a folder Home Assistant may not write to."""
    path = installed_path(hass)
    path.parent.mkdir(parents=True)
    path.write_bytes(OLD)
    hass_storage[STORAGE_KEY] = {"version": 1, "key": STORAGE_KEY, "data": {"sha256": sha(OLD)}}
    path.parent.chmod(0o555)
    yield path
    path.parent.chmod(0o755)


async def test_an_unwritable_blueprint_folder_does_not_stop_the_doors(
    hass: HomeAssistant, hass_storage: dict[str, Any], read_only_blueprint: Path
) -> None:
    await _setup(hass)
    assert await hass.async_add_executor_job(read_only_blueprint.read_bytes) == OLD  # replaced as a whole or not at all
    assert hass_storage[STORAGE_KEY]["data"] == {"sha256": sha(OLD)}


async def test_the_card_hears_when_installing_fails(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, read_only_blueprint: Path
) -> None:
    await _setup(hass)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": f"{DOMAIN}/blueprint", "install": True})
    response = await client.receive_json()
    assert response["success"] is False
    assert await hass.async_add_executor_job(read_only_blueprint.read_bytes) == OLD
