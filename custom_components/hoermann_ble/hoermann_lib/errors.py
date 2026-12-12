"""What can go wrong while talking to a drive - one type per cause, so a caller
(CLI, config flow) can tell the user what to do instead of just "failed"."""

from __future__ import annotations

HCI_CONNECTION_TIMEOUT = 0x08

# Bluetooth HCI reason codes seen or expected here (Core Spec Vol 1, Part F).
_DISCONNECT_REASONS = {
    HCI_CONNECTION_TIMEOUT: "connection lost, drive out of range?",
    0x13: "closed by the drive",
    0x16: "closed by our side",
    # Not about the parameters: the drive uses it for every disconnect of its own
    # (idle for 10 s, registration refused), whatever the connection interval is.
    0x3B: "closed by the drive",
    0x3E: "connection could not be established, drive out of range?",
}


class HoermannError(Exception):
    """Base class of everything this library raises about a drive."""


class DriveUnreachable(HoermannError):
    """No connection to the drive could be established. Nothing was sent."""


class DriveDisconnected(HoermannError):
    """The link dropped while we still needed it.

    `reason` is the HCI reason code, None if the Bluetooth stack doesn't tell
    (BlueZ via bleak and Home Assistant don't, the BT proxy of the CLI does).
    `outcome_unknown` is True if the drive may have acted on what we sent.
    """

    def __init__(self, phase: str, reason: int | None = None, *, outcome_unknown: bool = False):
        message = f"The drive disconnected while {phase}"
        if reason is not None:
            message += f" (reason 0x{reason:02x}: {_DISCONNECT_REASONS.get(reason, 'unknown')})"
        if outcome_unknown:
            message += ". The drive may have carried out the request anyway"
        super().__init__(message + ".")
        self.phase = phase
        self.reason = reason
        self.outcome_unknown = outcome_unknown


class NoAcknowledgement(HoermannError, TimeoutError):
    """The link is up, but the drive did not answer in time.

    `outcome_unknown` is True if the drive may have acted on what we sent."""

    def __init__(self, phase: str, *, outcome_unknown: bool = False):
        message = f"The drive is connected but did not answer while {phase}"
        if outcome_unknown:
            message += ". The drive may have carried out the request anyway"
        super().__init__(message + ".")
        self.phase = phase
        self.outcome_unknown = outcome_unknown


class ChallengeMissing(HoermannError):
    """The drive sent no challenge yet, so nothing can be signed. Nothing was sent."""

    def __init__(self) -> None:
        super().__init__("The drive sent no challenge, so no command can be signed. Nothing was sent.")


class PairingWindowClosed(HoermannError):
    """The drive doesn't accept a new registration (advertisement bit
    AdminsCanBeTeached is False). Nothing was sent."""

    def __init__(self) -> None:
        super().__init__(
            "The drive is not accepting a new registration. "
            "It must be put back into pairing mode first (Bluetooth reset: menu 19, parameter 02)."
        )


class RegistrationRejected(HoermannError):
    """The drive answered the registration with an error status."""


class PropertiesRejected(HoermannError):
    """The drive answered a SET_PROPERTIES batch with PROPERTIES_INVALID
    (e.g. an out-of-range value for one of the menus in that batch)."""
