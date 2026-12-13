"""The bundled card is served and loaded without a resource added by hand."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.http.server import StaticPathConfig
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.garage_door_ble.card import CARD_FILE, URL_BASE, async_register_card
from custom_components.garage_door_ble.const import DOMAIN


@pytest.fixture
def http(hass: HomeAssistant) -> MagicMock:
    server = MagicMock()
    server.async_register_static_paths = AsyncMock()
    hass.http = server
    return server


async def test_card_is_served_and_loaded(hass: HomeAssistant, http: MagicMock) -> None:
    hass.config.components.add("frontend")
    with patch("custom_components.garage_door_ble.card.add_extra_js_url") as add_js:
        await async_register_card(hass)

    assert http.async_register_static_paths.await_args is not None
    [paths] = http.async_register_static_paths.await_args.args
    [static] = paths
    assert isinstance(static, StaticPathConfig)
    assert static.url_path == URL_BASE
    assert (Path(static.path) / CARD_FILE).is_file()
    add_js.assert_called_once()
    url = add_js.call_args.args[1]
    assert url.startswith(f"{URL_BASE}/{CARD_FILE}?v=")


async def test_nothing_without_the_frontend(hass: HomeAssistant, http: MagicMock) -> None:
    with patch("custom_components.garage_door_ble.card.add_extra_js_url") as add_js:
        assert await async_setup_component(hass, DOMAIN, {})
    http.async_register_static_paths.assert_not_awaited()
    add_js.assert_not_called()
