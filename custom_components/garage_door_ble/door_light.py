"""The drive's light (ADR 0003): its channel toggles and it reports no state, so the state is assumed.

On while the door runs, off once the afterglow has passed: menu 26 of the drive, read after the first run.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import datetime

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later

from .const import CHANNEL_LIGHT, CONF_PRODUCT_ID, DEFAULT_AFTERGLOW, DOMAIN, MENU_AFTERGLOW
from .controller import DriveController, Sent
from .coordinator import DriveCoordinator
from .drive_lib.menu_settings import MenuSetting, menu_setting_for_number, menu_table_for_product
from .errors import may_have_gone_out, translated_error

_LOGGER = logging.getLogger(__name__)


def afterglow_seconds(setting: MenuSetting, value: int | None) -> float | None:
    """Menu 26 stores a choice ("60 Sek.", "Deaktiviert"), not seconds."""
    parameter = next((p for p in setting.parameters if p.value == value), None)
    if parameter is None:
        return None
    if match := re.match(r"(\d+) Sek", parameter.text):
        return float(match.group(1))
    return 0.0 if parameter.text == "Deaktiviert" else None


class DoorLight:
    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: DriveCoordinator,
        controller: DriveController,
        door_moving: Callable[[], bool],
    ) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._controller = controller
        self._door_moving = door_moving
        self.on: bool | None = False  # None: unknown, a toggle got no acknowledgement
        self._lock = asyncio.Lock()  # one toggle at a time: two quick "on" must not cancel out
        self.afterglow = DEFAULT_AFTERGLOW
        self._afterglow_read = False  # read from the drive, or nothing to read
        self._afterglow_task: asyncio.Task[None] | None = None
        self._was_moving = False
        self._cancel_off: CALLBACK_TYPE | None = None
        self._listeners: list[CALLBACK_TYPE] = []

    async def async_set(self, on: bool) -> None:
        """The light channel toggles, so it is only sent when the assumed state
        differs - checked once the toggle before it is through. While the door
        runs the drive ignores it (live). Unknown, it is sent and the wanted state
        assumed: if wrong, the user sees it and toggles once more."""
        async with self._lock:
            if on == self.on:
                return
            if self._door_moving():
                raise translated_error("door_moving")
            # It toggles: sent again, a command that was carried out after all
            # would be undone. Unknown now - the user decides, both ways possible.
            try:
                sent = await self._controller.async_send_channel(CHANNEL_LIGHT)
            except BaseException as exc:
                if may_have_gone_out(exc):
                    self._set_unknown()
                raise
            if sent is not Sent.ACKNOWLEDGED:
                self._set_unknown()
                raise translated_error("light_not_acknowledged")
            self._cancel_timer()
            self.on = on
            self._notify()

    def _set_unknown(self) -> None:
        self._cancel_timer()
        self.on = None
        self._notify()

    @callback
    def async_restore(self, on: bool) -> None:
        """After a restart: an assumed "on" still goes off after the afterglow."""
        self._cancel_timer()
        self.on = on
        if on:
            self._cancel_off = async_call_later(self._hass, self.afterglow, self._async_off)
        self._notify()

    @callback
    def async_start(self) -> CALLBACK_TYPE:
        """Follows the door's runs: on while running, off after the afterglow."""
        remove = self._coordinator.async_add_listener(self._async_on_update)

        @callback
        def _stop() -> None:
            remove()
            self._cancel_timer()
            if self._afterglow_task is not None:
                self._afterglow_task.cancel()  # no-op if done

        return _stop

    @callback
    def _async_on_update(self) -> None:
        moving = bool(self._coordinator.moving)
        if moving and not self._was_moving:
            self._cancel_timer()
            self.on = True
            self._notify()
        elif self._was_moving and not moving:
            if self.on:
                self._cancel_off = async_call_later(self._hass, self.afterglow, self._async_off)
            # Not "is None": the task starts eagerly and may be done before it is assigned.
            if not self._afterglow_read and (self._afterglow_task is None or self._afterglow_task.done()):
                # Right after a run: the drive is surely in reach.
                self._afterglow_task = self._hass.async_create_background_task(
                    self._async_read_afterglow(), f"{DOMAIN} afterglow {self._controller.address}"
                )
        self._was_moving = moving

    async def _async_read_afterglow(self) -> None:
        """Menu 26 from the drive; until then, and if that fails, DEFAULT_AFTERGLOW."""
        try:
            product_class = self._coordinator.product_class
            product_id = self._coordinator.entry.data.get(CONF_PRODUCT_ID)
            table = (
                None
                if product_class is None or product_id is None
                else menu_table_for_product(product_class, product_id)
            )
            setting = None if table is None else menu_setting_for_number(table.settings, MENU_AFTERGLOW)
            if setting is None:
                self._afterglow_read = True  # unknown drive: nothing to read
                return
            values = await self._controller.async_read_properties([setting.menu_group])
            if (seconds := afterglow_seconds(setting, values.get(setting.menu_group))) is not None:
                self.afterglow = seconds
            self._afterglow_read = True
        except HomeAssistantError as exc:
            _LOGGER.debug("%s: reading the afterglow failed, next run tries again: %s", self._controller.address, exc)

    @callback
    def _async_off(self, _now: datetime) -> None:
        self._cancel_off = None
        self.on = False
        self._notify()

    def _cancel_timer(self) -> None:
        if self._cancel_off is not None:
            self._cancel_off()
            self._cancel_off = None

    @callback
    def async_add_listener(self, update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    def _notify(self) -> None:
        for update in list(self._listeners):
            update()
