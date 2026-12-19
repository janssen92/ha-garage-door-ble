"""The notification blueprint ships with the integration: setup puts it into the config's blueprint folder.

HACS installs only `custom_components/`, so without this the blueprint had to be imported by hand. A newer version
replaces the installed one only while that is still what the integration wrote; changes by the user are kept.
"""

from __future__ import annotations

import hashlib
import logging
from enum import Enum
from pathlib import Path
from typing import Any, Final, Literal, TypedDict

import probatio
from homeassistant.components.websocket_api import async_register_command
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import async_response, require_admin, websocket_command
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util.file import write_utf8_file_atomic

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

BUNDLED: Final = Path(__file__).parent / "blueprints" / "tor_offen.yaml"
STORAGE_KEY: Final = f"{DOMAIN}.blueprint"
STORAGE_VERSION: Final = 1


class Stored(TypedDict, total=False):
    sha256: str
    reload_pending: bool


class BlueprintAction(Enum):
    WRITE = "write"
    ADOPT = "adopt"
    KEEP = "keep"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def blueprint_action(installed: bytes | None, bundled: bytes, last_written_sha: str | None) -> BlueprintAction:
    if installed is None:
        return BlueprintAction.WRITE
    if installed == bundled:
        return BlueprintAction.KEEP if last_written_sha == sha256(bundled) else BlueprintAction.ADOPT
    return BlueprintAction.WRITE if last_written_sha == sha256(installed) else BlueprintAction.KEEP


type BlueprintStatus = Literal["current", "missing", "modified"]


def blueprint_status(current: bytes | None, bundled: bytes) -> BlueprintStatus:
    """For the card: is the blueprint there as shipped? "modified" also means another version kept on purpose."""
    if current is None:
        return "missing"
    return "current" if current == bundled else "modified"


def installed_path(hass: HomeAssistant) -> Path:
    return Path(hass.config.path("blueprints", "automation", DOMAIN, BUNDLED.name))


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _write(path: Path, data: bytes) -> None:
    """All or nothing: a half-written file would look like the user's change and be kept for good."""
    path.parent.mkdir(parents=True, exist_ok=True)
    write_utf8_file_atomic(str(path), data, mode="wb")


async def async_install_blueprint(hass: HomeAssistant) -> BlueprintStatus:
    store: Store[Stored] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
    stored: Stored = await store.async_load() or {}
    path = installed_path(hass)
    bundled = await hass.async_add_executor_job(BUNDLED.read_bytes)
    current = await hass.async_add_executor_job(_read, path)
    action = blueprint_action(current, bundled, stored.get("sha256"))
    if action is BlueprintAction.KEEP and not stored.get("reload_pending"):
        if current != bundled:
            _LOGGER.debug("Blueprint %s changed by the user, not updated", path)
        return blueprint_status(current, bundled)
    if action is BlueprintAction.WRITE:
        await hass.async_add_executor_job(_write, path, bundled)
        _LOGGER.info("Blueprint installed: %s", path)
        current = bundled
    if action is not BlueprintAction.KEEP:
        # The hash alone cannot tell a failed reload: a deleted file is written back under the same hash.
        await store.async_save({**stored, "reload_pending": True})
    if "automation" in hass.config.components:
        # Automations built from a blueprint keep the version they were loaded with until reloaded. Home Assistant
        # restarts only those whose config changed.
        await hass.services.async_call("automation", "reload", blocking=True)
    written = sha256(bundled) if action is not BlueprintAction.KEEP else stored.get("sha256")
    await store.async_save({"sha256": written} if written is not None else {})
    return blueprint_status(current, bundled)


@callback
def async_register_blueprint_command(hass: HomeAssistant) -> None:
    async_register_command(hass, ws_blueprint)


@require_admin
@websocket_command({probatio.Required("type"): f"{DOMAIN}/blueprint", probatio.Optional("install"): bool})
@async_response
async def ws_blueprint(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    if msg.get("install"):
        status = await async_install_blueprint(hass)
    else:
        bundled = await hass.async_add_executor_job(BUNDLED.read_bytes)
        status = blueprint_status(await hass.async_add_executor_job(_read, installed_path(hass)), bundled)
    connection.send_result(msg["id"], {"status": status, "path": f"{DOMAIN}/{BUNDLED.name}"})
