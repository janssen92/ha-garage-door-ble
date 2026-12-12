"""Warning when a paired drive accepts new pairings (spec #2, user story 27).

Anyone in Bluetooth range who has the drive's QR text could then pair and move
the door. The flag sits in the short status packet, which an idle drive rarely
sends: the last value seen counts, and while none has been seen (after a
restart or reload) a warning stays as it is.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .coordinator import HoermannCoordinator


def issue_id(entry: ConfigEntry) -> str:
    return f"pairing_window_open_{entry.entry_id}"


@callback
def async_watch_pairing_window(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: HoermannCoordinator
) -> CALLBACK_TYPE:
    @callback
    def _check() -> None:
        open_ = coordinator.info.admins_can_be_teached if coordinator.info else None
        if open_:
            ir.async_create_issue(
                hass,
                DOMAIN,
                issue_id(entry),
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key="pairing_window_open",
                translation_placeholders={"name": entry.title},
            )
        elif open_ is False:
            ir.async_delete_issue(hass, DOMAIN, issue_id(entry))

    _check()
    return coordinator.async_add_listener(_check)


@callback
def async_forget_pairing_window(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The entry is gone or no longer paired: nothing to warn about."""
    ir.async_delete_issue(hass, DOMAIN, issue_id(entry))
