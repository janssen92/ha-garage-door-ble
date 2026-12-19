"""Errors of a command: shown to the user in their language (`exceptions` in the translations),
and whether it may have gone out.
"""

from __future__ import annotations

import asyncio

from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN


def translated_error(key: str) -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


def may_have_gone_out(exc: BaseException) -> bool:
    """A cancelled call may have been cut off after the command went out; a lost connection says so itself."""
    return isinstance(exc, asyncio.CancelledError) or bool(getattr(exc.__cause__, "outcome_unknown", False))
