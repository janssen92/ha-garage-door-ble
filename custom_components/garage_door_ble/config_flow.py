"""Config flow for Garage Door BLE.

A drive is found by its advertisement: discovery, or - added by hand - by
moving the door while the flow listens (a pick list as fallback). Then either
pair it - the QR text from the drive's nameplate, registration over Home
Assistant's Bluetooth, the Tor-Schlüssel goes into the entry - or set it up as a
sensors-only entry (state from the advertisement), which can be paired later via
reconfigure.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import probatio
from homeassistant.components.bluetooth import (
    BluetoothCallbackMatcher,
    BluetoothChange,
    BluetoothScanningMode,
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
    async_last_service_info,
    async_register_callback,
    async_scanner_count,
)
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_PRODUCT_CLASS,
    CONF_PRODUCT_ID,
    CONF_PRODUCT_NAME,
    CONF_QR_PREFIX,
    CONF_ROOT_ID,
    CONF_ROOT_KEY,
    CONF_SCAN_INTERVAL,
    CONF_SERIAL_NO,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MANUFACTURER_ID,
    MAX_SCAN_INTERVAL,
    STATUS_PACKET_TTL,
)
from .controller import async_register
from .drive_lib import (
    AdvertisementInfo,
    Credentials,
    DriveDisconnected,
    DriveError,
    DriveUnreachable,
    NoAcknowledgement,
    PairingWindowClosed,
    QrFormatError,
    QrSerialMismatch,
    RegistrationRejected,
)
from .drive_lib.advertisement import LONG_PACKET_MIN_LEN
from .drive_lib.crypto_rsa import load_device_public_key
from .drive_lib.protocol import QrText

_LOGGER = logging.getLogger(__name__)

CONF_QR_TEXT = "qr_text"
# How long the flow waits for the user to move the door.
IDENTIFY_TIMEOUT = 120.0
_IDENTIFY_PLACEHOLDERS = {"minutes": str(round(IDENTIFY_TIMEOUT / 60))}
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

    def status_seen_since(self, since: float) -> bool:
        short = self._packets.get(False)
        return short is not None and short[1] >= since

    def pairing_window_open(self, now: float) -> bool | None:
        """None if unknown - then only the drive itself can tell."""
        short = self._packets.get(False)
        if short is None or now - short[1] >= STATUS_PACKET_TTL or self.info is None:
            return None
        return self.info.admins_can_be_teached


class _MovementWatch:
    """Which drive moves? Home Assistant replays the last advertisement to a new
    listener and passes on only changed ones, so older packets are the baseline.

    A drive moves if a status packet seen after the start says so (an older one
    may be from the last trip), or if its long packet changes - it carries the
    position. During a trip a proxy may catch only long packets, and a lone long
    packet does not tell the product class needed to read the position, so the
    whole packet is compared."""

    def __init__(self, since: float) -> None:
        self._since = since
        self.advertisements: dict[str, _Advertisement] = {}
        self._first_long_packet: dict[str, bytes] = {}

    def moved(self, service_info: BluetoothServiceInfoBleak) -> bool:
        address = service_info.address
        advertisement = self.advertisements.setdefault(address, _Advertisement())
        advertisement.add(service_info)
        payload = service_info.manufacturer_data[MANUFACTURER_ID]  # the callback matcher asks for it
        if len(payload) >= LONG_PACKET_MIN_LEN:
            return self._first_long_packet.setdefault(address, payload) != payload
        info = advertisement.info
        return info is not None and bool(info.in_action) and advertisement.status_seen_since(self._since)


def pairing_error(exc: DriveError | ValueError) -> str:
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


class DriveConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> DriveOptionsFlow:
        return DriveOptionsFlow()

    def __init__(self) -> None:
        self._address: str | None = None
        self._advertisement = _Advertisement()
        self._discovered: dict[str, BluetoothServiceInfoBleak] = {}
        self._identify_task: asyncio.Task[tuple[str, _Advertisement] | None] | None = None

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
        """Added by hand: is there Bluetooth, and a drive in range?"""
        try:
            scanners = async_scanner_count(self.hass, connectable=False)
        except RuntimeError:  # the Bluetooth integration is not set up
            scanners = 0
        if scanners == 0:
            return self.async_abort(reason="no_bluetooth")
        self._discovered = self._unconfigured_drives()
        if not self._discovered:
            return self.async_show_form(step_id="none_found", data_schema=probatio.Schema({}))
        if len(self._discovered) == 1:  # nothing to tell apart
            return await self._async_take(next(iter(self._discovered.values())))
        return self.async_show_menu(
            step_id="user",
            menu_options=["identify", "pick"],
            description_placeholders={"count": str(len(self._discovered))},
        )

    def _unconfigured_drives(self) -> dict[str, BluetoothServiceInfoBleak]:
        configured = self._async_current_ids(include_ignore=False)
        return {
            service_info.address: service_info
            for service_info in async_discovered_service_info(self.hass, connectable=False)
            if MANUFACTURER_ID in service_info.manufacturer_data and service_info.address not in configured
        }

    async def async_step_none_found(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Search again."""
        return await self.async_step_user()

    async def async_step_identify(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The user moves the door; the drive that reports it is theirs."""
        if self._identify_task is None:
            # In the background: it waits for the user, not for Home Assistant.
            self._identify_task = self.hass.async_create_background_task(
                self._async_wait_for_movement(), "garage_door_ble identify"
            )
        if not self._identify_task.done():
            return self.async_show_progress(
                step_id="identify",
                progress_action="identify",
                progress_task=self._identify_task,
                description_placeholders=_IDENTIFY_PLACEHOLDERS,
            )
        found = self._identify_task.result()
        self._identify_task = None
        if found is None:
            return self.async_show_progress_done(next_step_id="not_identified")
        self._address, self._advertisement = found
        await self.async_set_unique_id(self._address, raise_on_progress=False)
        self._abort_if_unique_id_configured()  # set up elsewhere in the very last moment
        return self.async_show_progress_done(next_step_id="choose")

    async def _async_wait_for_movement(self) -> tuple[str, _Advertisement] | None:
        watch = _MovementWatch(since=time.monotonic())
        found: asyncio.Future[str] = self.hass.loop.create_future()

        @callback
        def _seen(service_info: BluetoothServiceInfoBleak, _change: BluetoothChange) -> None:
            # Asked each time: a drive may get set up elsewhere meanwhile (its Discovered card).
            configured = self._async_current_ids(include_ignore=False)
            if not found.done() and service_info.address not in configured and watch.moved(service_info):
                found.set_result(service_info.address)

        cancel = async_register_callback(
            self.hass,
            _seen,
            BluetoothCallbackMatcher(manufacturer_id=MANUFACTURER_ID, connectable=False),
            BluetoothScanningMode.PASSIVE,
        )
        try:
            async with asyncio.timeout(IDENTIFY_TIMEOUT):
                address = await found
        except TimeoutError:
            return None
        finally:
            cancel()
        return address, watch.advertisements[address]

    async def async_step_not_identified(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="not_identified",
            menu_options=["identify", "pick"],
            description_placeholders=_IDENTIFY_PLACEHOLDERS,
        )

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The fallback: the list of drives in range."""
        if user_input is not None:
            return await self._async_take(self._discovered[user_input[CONF_ADDRESS]])
        self._discovered = self._unconfigured_drives()  # minutes may have passed since the user step
        if not self._discovered:
            return await self.async_step_user()
        choices = {address: f"{address} · {info.rssi} dBm" for address, info in self._discovered.items()}
        return self.async_show_form(
            step_id="pick",
            data_schema=probatio.Schema({probatio.Required(CONF_ADDRESS): probatio.In(choices)}),
        )

    async def _async_take(self, service_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        await self.async_set_unique_id(service_info.address, raise_on_progress=False)
        self._abort_if_unique_id_configured()
        self._address = service_info.address
        self._advertisement.add(service_info)
        return await self.async_step_choose()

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
            except (DriveError, QrFormatError, QrSerialMismatch) as exc:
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
        return f"Garage door {self._address}"


class DriveOptionsFlow(OptionsFlowWithReload):
    """How often to ask for the position (active scan); explained in strings.json."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data={CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL])})
        current = self.config_entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        schema = probatio.Schema(
            {
                probatio.Required(CONF_SCAN_INTERVAL, default=current): NumberSelector(
                    NumberSelectorConfig(
                        min=0,
                        max=MAX_SCAN_INTERVAL,
                        step=1,
                        unit_of_measurement="min",
                        mode=NumberSelectorMode.BOX,
                    )
                )
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
