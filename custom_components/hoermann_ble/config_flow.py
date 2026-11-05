"""Config flow for Hörmann BlueSecur.

A drive is found by its advertisement (discovery or a pick list) and set up as a
sensors-only entry (state from the advertisement, no Tor-Schlüssel). Pairing in
Home Assistant (QR text, reconfigure) follows in a separate step, see the spec.
"""

from __future__ import annotations

from typing import Any

import probatio
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak, async_discovered_service_info
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback

from .const import (
    CONF_DISCRETE_OPEN_CLOSE,
    CONF_PRODUCT_CLASS,
    CONF_PRODUCT_ID,
    CONF_PRODUCT_NAME,
    CONF_SERIAL_NO,
    DOMAIN,
    MANUFACTURER_ID,
)
from .hoermann_lib import AdvertisementInfo


def _product_data(info: AdvertisementInfo | None) -> dict[str, Any]:
    if info is None or info.product_class is None:
        return {}
    return {
        CONF_PRODUCT_CLASS: info.product_class,
        CONF_PRODUCT_ID: info.product_id,
        CONF_PRODUCT_NAME: info.product_name,
        CONF_SERIAL_NO: None if info.serial_no is None else str(info.serial_no),
    }


def _parse_service_info(service_info: BluetoothServiceInfoBleak) -> AdvertisementInfo | None:
    payload = service_info.manufacturer_data.get(MANUFACTURER_ID)
    if payload is None:
        return None
    return AdvertisementInfo.from_scan(service_info.address, service_info.rssi, [payload])


class HoermannConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._address: str | None = None
        self._info: AdvertisementInfo | None = None
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> HoermannOptionsFlow:
        return HoermannOptionsFlow()

    # --- finding the drive -------------------------------------------------

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._address = discovery_info.address
        self._info = _parse_service_info(discovery_info)
        self.context["title_placeholders"] = {"name": self._default_title()}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return await self._async_finish()
        self._set_confirm_only()
        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={"name": self._default_title(), "address": self._address or ""},
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            self._address = address
            self._info = _parse_service_info(self._discovered[address])
            return await self._async_finish()

        configured = self._async_current_ids(include_ignore=False)
        for service_info in async_discovered_service_info(self.hass, connectable=False):
            if MANUFACTURER_ID in service_info.manufacturer_data and service_info.address not in configured:
                self._discovered[service_info.address] = service_info
        if not self._discovered:
            return self.async_abort(reason="no_devices_found")

        choices = {address: f"{info.name} ({address})" for address, info in self._discovered.items()}
        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema({probatio.Required(CONF_ADDRESS): probatio.In(choices)}),
        )

    # --- helpers -----------------------------------------------------------

    def _default_title(self) -> str:
        if self._info is not None and self._info.product_name:
            return f"{self._info.product_name} {self._address}"
        return f"Hörmann {self._address}"

    async def _async_finish(self) -> ConfigFlowResult:
        return self.async_create_entry(title=self._default_title(), data=_product_data(self._info))


class HoermannOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema({probatio.Required(CONF_DISCRETE_OPEN_CLOSE, default=False): bool}),
                self.config_entry.options,
            ),
        )
