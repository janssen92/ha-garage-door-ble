"""The notification blueprint ships with the integration: setup puts it into the config's blueprint folder.

HACS installs only `custom_components/`, so without this the blueprint had to be imported by hand. A newer version
replaces the installed one only while that is still what the integration wrote; changes by the user are kept.
"""

from __future__ import annotations

import hashlib
import logging
from enum import Enum
from pathlib import Path
from typing import Final

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

BUNDLED: Final = Path(__file__).parent / "blueprints" / "tor_offen.yaml"
STORAGE_KEY: Final = f"{DOMAIN}.blueprint"
STORAGE_VERSION: Final = 1


class BlueprintAction(Enum):
    WRITE = "write"  # (re)write the bundled blueprint
    REMEMBER = "remember"  # already the bundled content: only remember it as ours
    KEEP = "keep"  # leave the file alone


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def blueprint_action(current: bytes | None, bundled: bytes, written: str | None) -> BlueprintAction:
    """What to do with the installed blueprint `current` (None: missing); `written`: hash of what we wrote last."""
    if current is None:
        return BlueprintAction.WRITE
    if current == bundled:
        return BlueprintAction.KEEP if written == sha256(bundled) else BlueprintAction.REMEMBER
    return BlueprintAction.WRITE if written == sha256(current) else BlueprintAction.KEEP


def installed_path(hass: HomeAssistant) -> Path:
    return Path(hass.config.path("blueprints", "automation", DOMAIN, BUNDLED.name))


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


async def async_install_blueprint(hass: HomeAssistant) -> None:
    store: Store[dict[str, str]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
    stored = await store.async_load() or {}
    path = installed_path(hass)
    bundled = await hass.async_add_executor_job(BUNDLED.read_bytes)
    current = await hass.async_add_executor_job(_read, path)
    action = blueprint_action(current, bundled, stored.get("sha256"))
    if action is BlueprintAction.KEEP:
        if current != bundled:
            _LOGGER.debug("Blueprint %s changed by the user, not updated", path)
        return
    if action is BlueprintAction.WRITE:
        await hass.async_add_executor_job(_write, path, bundled)
        _LOGGER.info("Blueprint installed: %s", path)
    await store.async_save({"sha256": sha256(bundled)})
    if action is BlueprintAction.WRITE and current is not None and "automation" in hass.config.components:
        # Automations from the blueprint would keep the old version until the next restart.
        from homeassistant.components.automation.helpers import async_get_blueprints  # noqa: PLC0415

        await async_get_blueprints(hass).async_reset_cache()
        await hass.services.async_call("automation", "reload")
