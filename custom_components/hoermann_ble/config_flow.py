"""Config flow for Hörmann BlueSecur.

A drive is found by its advertisement (discovery or a pick list). Then either
pair it - the QR text from the drive's nameplate, registration over Home
Assistant's Bluetooth, the Tor-Schlüssel goes into the entry - or set it up as a
sensors-only entry (state from the advertisement), which can be paired later via
reconfigure.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import probatio
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
    async_last_service_info,
)
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .const import (
    CONF_PRODUCT_CLASS,
    CONF_PRODUCT_ID,
    CONF_PRODUCT_NAME,
    CONF_QR_PREFIX,
    CONF_ROOT_ID,
    CONF_ROOT_KEY,
    CONF_SERIAL_NO,
    DOMAIN,
    MANUFACTURER_ID,
    STATUS_PACKET_TTL,
)
from .controller import async_register
from .hoermann_lib import (
    AdvertisementInfo,
    Credentials,
    DriveDisconnected,
    DriveUnreachable,
    HoermannError,
    NoAcknowledgement,
    PairingWindowClosed,
    QrFormatError,
    QrSerialMismatch,
    RegistrationRejected,
)
from .hoermann_lib.advertisement import LONG_PACKET_MIN_LEN
from .hoermann_lib.crypto_rsa import load_device_public_key
from .hoermann_lib.protocol import QrText

_LOGGER = logging.getLogger(__name__)

CONF_QR_TEXT = "qr_text"
QR_SCHEMA = probatio.Schema(
    # A password field: the QR text is no secret, but it has no business on screenshots either.
    {probatio.Required(CONF_QR_TEXT): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))}
)


def _product_data(info: AdvertisementInfo | None) -> dict[str, Any]:
    """What the advertisement told; the coordinator fills in the rest later."""
    data: dict[str, Any] = {}
    if info is None:
        return data
    if info.serial_no is not None:  # the long packet alone has it
        data[CONF_SERIAL_NO] = str(info.serial_no)
    if info.product_class is not None:  # needs both packets
        data |= {
            CONF_PRODUCT_CLASS: info.product_class,
            CONF_PRODUCT_ID: info.product_id,
            CONF_PRODUCT_NAME: info.product_name,
        }
    return data


def _key_data(credentials: Credentials) -> dict[str, Any]:
    return {
        CONF_ROOT_ID: credentials.root_id,
        CONF_ROOT_KEY: credentials.root_key.hex(),
        CONF_QR_PREFIX: credentials.qr_prefix,
    }


class _Advertisement:
    """The drive sends two packets - the long one with the serial number, the
    short one with the status flags (pairing window) - and Bluetooth hands over
    only the latest. Keeps both, like the coordinator.

    An idle drive sends almost only the long packet, so the short one can be
    old: the pairing window counts only while it is fresh."""

    def __init__(self) -> None:
        self._packets: dict[bool, tuple[bytes, float]] = {}  # is it the long packet? -> payload, when seen
        self.info: AdvertisementInfo | None = None

    def add(self, service_info: BluetoothServiceInfoBleak | None) -> None:
        if service_info is None or (payload := service_info.manufacturer_data.get(MANUFACTURER_ID)) is None:
            return
        self._packets[len(payload) >= LONG_PACKET_MIN_LEN] = (payload, service_info.time)
        payloads = [payload for payload, _seen in self._packets.values()]
        self.info = AdvertisementInfo.from_scan(service_info.address, service_info.rssi, payloads)

    def pairing_window_open(self, now: float) -> bool | None:
        """None if unknown - then only the drive itself can tell."""
        short = self._packets.get(False)
        if short is None or now - short[1] >= STATUS_PACKET_TTL or self.info is None:
            return None
        return self.info.admins_can_be_teached


def pairing_error(exc: HoermannError | ValueError) -> str:
    """The error key shown in the form - one per thing the user can do about it."""
    match exc:
        # The drive may have handed out a key we never received.
        case NoAcknowledgement(outcome_unknown=True) | DriveDisconnected(outcome_unknown=True):
            return "outcome_unknown"
        case QrFormatError():
            return "qr_invalid"
        case QrSerialMismatch():
            return "qr_wrong_drive"
        # Outside its pairing window the drive just doesn't answer (live).
        case PairingWindowClosed() | NoAcknowledgement():
            return "pairing_window_closed"
        case RegistrationRejected():
            return "registration_rejected"
        case DriveDisconnected():
            return "disconnected"
        case DriveUnreachable():
            return "cannot_connect"
        case _:
            return "unknown"


class HoermannConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._address: str | None = None
        self._advertisement = _Advertisement()
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}

    # --- finding the drive -------------------------------------------------

    @property
    def _info(self) -> AdvertisementInfo | None:
        return self._advertisement.info

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address)
        self._abort_if_unique_id_configured()
        self._address = discovery_info.address
        self._advertisement.add(discovery_info)
        self.context["title_placeholders"] = {"name": self._default_title()}
        return await self.async_step_choose()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            await self.async_set_unique_id(address, raise_on_progress=False)
            self._abort_if_unique_id_configured()
            self._address = address
            self._advertisement.add(self._discovered[address])
            return await self.async_step_choose()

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

    async def async_step_choose(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="choose",
            menu_options=["pair", "sensors_only"],
            description_placeholders={"name": self._default_title(), "address": self._address or ""},
        )

    async def async_step_sensors_only(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_create_entry(title=self._default_title(), data=_product_data(self._info))

    # --- pairing -----------------------------------------------------------

    async def async_step_pair(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"name": self._default_title(), "error": ""}
        if user_input is not None:
            try:
                credentials = await self._async_pair(user_input[CONF_QR_TEXT])
            except (HoermannError, QrFormatError, QrSerialMismatch) as exc:
                errors["base"] = pairing_error(exc)
                # Never the QR text or a key; the serial numbers of a mismatch stay out too.
                detail = "" if isinstance(exc, QrSerialMismatch) else str(exc)
                placeholders["error"] = detail
                _LOGGER.debug("Pairing %s failed: %s %s", self._address, type(exc).__name__, detail)
            except Exception:
                errors["base"] = "unknown"
                _LOGGER.exception("Pairing %s failed unexpectedly", self._address)
            else:
                data = {**_product_data(self._info), **_key_data(credentials)}
                if self.source == "reconfigure":
                    return self.async_update_reload_and_abort(
                        self._get_reconfigure_entry(), data_updates=data, reason="paired"
                    )
                return self.async_create_entry(title=self._default_title(), data=data)
        return self.async_show_form(
            step_id="pair", data_schema=QR_SCHEMA, errors=errors, description_placeholders=placeholders
        )

    async def _async_pair(self, qr_text: str) -> Credentials:
        assert self._address is not None
        qr = QrText.parse(qr_text)
        load_device_public_key(qr.public_key_der)  # a broken key is a QR error, before waking the drive
        # The latest advertisement: the pairing window may have opened in the meantime.
        self._advertisement.add(async_last_service_info(self.hass, self._address, connectable=False))
        info = self._info
        if info is not None and info.serial_no is not None:
            qr.ensure_matches(info.serial_no)
        window_open = self._advertisement.pairing_window_open(time.monotonic())
        if window_open is False:
            raise PairingWindowClosed  # no need to wake the drive for that
        return await async_register(
            self.hass, self._address, self._default_title(), qr_text, pairing_window_open=window_open
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pair a sensors-only drive later, or pair again (e.g. after a Bluetooth reset)."""
        entry = self._get_reconfigure_entry()
        self._address = entry.unique_id
        self._advertisement.add(async_last_service_info(self.hass, entry.unique_id or "", connectable=False))
        return await self.async_step_pair()

    # --- helpers -----------------------------------------------------------

    def _default_title(self) -> str:
        if self.source == "reconfigure":
            return self._get_reconfigure_entry().title
        if self._info is not None and self._info.product_name:
            return f"{self._info.product_name} {self._address}"
        return f"Hörmann {self._address}"
