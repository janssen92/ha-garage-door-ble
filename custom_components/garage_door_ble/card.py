"""The bundled Lovelace card and dashboard strategy: served by the integration, loaded on every page.

So there is no resource to add by hand. Without the frontend (e.g. a headless setup) there is nothing to do.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http.server import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .const import DOMAIN

URL_BASE: Final = f"/{DOMAIN}"
CARD_FILE: Final = "garage-door-ble-card.js"
FRONTEND_DIR: Final = Path(__file__).parent / "frontend"


async def async_register_card(hass: HomeAssistant) -> None:
    if "frontend" not in hass.config.components or hass.http is None:
        return
    integration = await async_get_integration(hass, DOMAIN)
    await hass.http.async_register_static_paths([StaticPathConfig(URL_BASE, str(FRONTEND_DIR), cache_headers=False)])
    # The version busts the browser's cache after an update.
    add_extra_js_url(hass, f"{URL_BASE}/{CARD_FILE}?v={integration.version}")
