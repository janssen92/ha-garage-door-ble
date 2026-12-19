"""Which Bluetooth adapters and proxies reach a drive.

An unavailable drive alone does not tell whether the proxy is down or the drive
is silent: this tells them apart.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from habluetooth import HaScannerRegistration, get_manager
from homeassistant.components import bluetooth
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback


class Reach(StrEnum):
    NO_ADAPTER = "no_adapter"
    NOT_HEARD = "not_heard"
    HEARD = "heard"


@dataclass(frozen=True)
class BluetoothPath:
    reach: Reach
    adapters: tuple[str, ...]
    heard_by: tuple[str, ...]


def bluetooth_path(adapters: Iterable[str], heard_by: Iterable[str]) -> BluetoothPath:
    """`adapters`: the adapters and proxies that can connect; `heard_by`: those of them that hear the drive."""
    adapters, heard_by = tuple(sorted(adapters)), tuple(sorted(heard_by))
    if not adapters:
        reach = Reach.NO_ADAPTER
    elif not heard_by:
        reach = Reach.NOT_HEARD
    else:
        reach = Reach.HEARD
    return BluetoothPath(reach, adapters, heard_by)


@callback
def async_bluetooth_path(hass: HomeAssistant, address: str) -> BluetoothPath:
    return bluetooth_path(
        (scanner.name for scanner in bluetooth.async_current_scanners(hass) if scanner.connectable),
        (found.scanner.name for found in bluetooth.async_scanner_devices_by_address(hass, address, connectable=True)),
    )


@callback
def async_track_adapters(on_change: CALLBACK_TYPE) -> CALLBACK_TYPE:
    """`on_change` whenever an adapter or proxy comes or goes."""

    @callback
    def _changed(_registration: HaScannerRegistration) -> None:
        on_change()

    return get_manager().async_register_scanner_registration_callback(_changed, None)
