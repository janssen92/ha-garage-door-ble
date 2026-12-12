"""Active scans. The drive sends its long packet (position, maintenance, serial)
only as a scan response, and Home Assistant scans passively by default - then
no position comes at all, not even during a run (docs/drive.md). So the
integration asks for active scans: after start-up and on the "query position"
button, during every run, and every few minutes. They are bus-wide; Home
Assistant merges concurrent requests into one window."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from homeassistant.components.bluetooth import async_request_active_scan
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN, PERIODIC_SCAN_DURATION


async def async_scan(hass: HomeAssistant, duration: float) -> None:
    """Returns when the scan window is over."""
    await async_request_active_scan(hass, duration)


class PeriodicScan:
    """One timer for all drives, at the shortest interval any of them asks for."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._wishes: list[int] = []  # minutes, one per set-up drive; 0: none
        self._interval = 0
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._task: asyncio.Task[None] | None = None

    @callback
    def async_add_drive(self, minutes: int) -> CALLBACK_TYPE:
        self._wishes.append(minutes)
        self._reschedule()

        @callback
        def remove() -> None:
            self._wishes.remove(minutes)
            self._reschedule()

        return remove

    def _reschedule(self) -> None:
        interval = min((m for m in self._wishes if m > 0), default=0)
        if interval == self._interval:
            return
        self._interval = interval
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None
        if interval:
            self._cancel_timer = async_track_time_interval(self._hass, self._async_tick, timedelta(minutes=interval))
        elif self._task is not None:
            self._task.cancel()

    @callback
    def _async_tick(self, _now: datetime) -> None:
        if self._task is None or self._task.done():
            self._task = self._hass.async_create_background_task(
                async_scan(self._hass, PERIODIC_SCAN_DURATION), f"{DOMAIN} periodic active scan"
            )


_PERIODIC: HassKey[PeriodicScan] = HassKey(f"{DOMAIN}_periodic_scan")


def periodic_scan(hass: HomeAssistant) -> PeriodicScan:
    if _PERIODIC not in hass.data:
        hass.data[_PERIODIC] = PeriodicScan(hass)
    return hass.data[_PERIODIC]
