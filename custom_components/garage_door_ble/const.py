"""Constants for Garage Door BLE."""

from typing import Final

DOMAIN: Final = "garage_door_ble"

# Bluetooth SIG company identifier of Hoermann (0x07B4) - the drive's
# advertisement carries its status as manufacturer data under this id.
MANUFACTURER_ID: Final = 1972

CONF_ROOT_ID: Final = "root_id"
CONF_ROOT_KEY: Final = "root_key_hex"
CONF_QR_PREFIX: Final = "qr_prefix"
CONF_PRODUCT_CLASS: Final = "product_class"
CONF_PRODUCT_ID: Final = "product_id"
CONF_PRODUCT_NAME: Final = "product_name"
CONF_SERIAL_NO: Final = "serial_no"

# The short "status" advertisement packet (moving, low battery, ...) is reported
# only when it changes, and some scanners see it only around activity. A status
# flag older than this is not trusted for the moving state any more.
STATUS_PACKET_TTL: Final = 30.0
# Without a fresh status packet the door counts as moving while its position
# changed within this many seconds.
POSITION_SETTLE_TIME: Final = 10.0

# The long packet (position, maintenance, serial) is a scan response: a passive
# scanner does not get it from a resting drive. An active scan of this many
# seconds asks for it - on the button, and once after setup while no position
# is known, ACTIVE_SCAN_DELAY seconds later so the scanners can connect first.
ACTIVE_SCAN_DURATION: Final = 10.0
ACTIVE_SCAN_DELAY: Final = 60.0
# A run (status packet "moving", or a command sent) is followed by active scans
# of RUN_SCAN_DURATION seconds (Home Assistant's maximum), as long as the drive
# reports moving but at most RUN_SCAN_ROUNDS of them - a run takes ~20 s.
RUN_SCAN_DURATION: Final = 35.0
RUN_SCAN_ROUNDS: Final = 3
# And one short active scan for all drives together every few minutes, so the
# position stays current even if a run was missed. Minutes, an option per drive
# (0: off); one scan covers all drives, so the shortest interval set applies.
CONF_SCAN_INTERVAL: Final = "scan_interval"
DEFAULT_SCAN_INTERVAL: Final = 5
MAX_SCAN_INTERVAL: Final = 720  # Home Assistant scans actively every 12 h anyway
PERIODIC_SCAN_DURATION: Final = 5.0

# Channel numbers, verified live on a SupraMatic 4 (docs/drive.md).
# Channel 6 is rejected by that drive (it drops the link) and not used.
CHANNEL_IMPULSE: Final = 1  # only used to stop a running door, see door.py
CHANNEL_LIGHT: Final = 2  # toggles
CHANNEL_VENTILATION: Final = 3  # partial opening = ventilation position
CHANNEL_OPEN: Final = 4
CHANNEL_CLOSE: Final = 5

# After a command has been sent, the run must show (position or status) within this
# many seconds, otherwise the command counts as not carried out.
START_CONFIRM_TIMEOUT: Final = 10.0
# A command sent without error after which the door still stands this long is
# sent once more (seen live: the first "close" shortly after a run was not taken).
# The run shows in the status packet within ~1.5 s.
START_RETRY_AFTER: Final = 5.0
# ... or this soon if the drive did not acknowledge it: live, it had dropped the
# command then. (Right before it goes out again, the door must still stand.)
START_RETRY_UNACKNOWLEDGED: Final = 1.0
# A stop waits at most this long for the run to be confirmed, then it is dropped.
STOP_CONFIRM_TIMEOUT: Final = 10.0
# Right before the impulse goes out, the door must still run: its position
# changed within this many seconds ...
STOP_FRESH_POSITION: Final = 3.0
# ... and is not expected this close (in %) to the end it runs towards when the
# impulse arrives - an impulse on a door that has reached it starts it again.
STOP_END_MARGIN: Final = 5.0
# Where the door is when the impulse arrives is extrapolated from its last seen
# position: over the age of that position plus STOP_LATENCY seconds, with the
# observed speed but at least STOP_MIN_SPEED %/s: a full run takes 18 s up and
# 22 s down (docs/drive.md), 4.5-5.6 %/s. (It was 15 %/s, a guess from positions
# seen 15 % apart - live, that dropped every stop below ~25 %.)
STOP_LATENCY: Final = 1.0
STOP_MIN_SPEED: Final = 6.0
# The speed is measured over at least this many seconds: positions come several
# times a second, two of them give a jumpy speed.
SPEED_MIN_INTERVAL: Final = 1.0
# A stop the drive did not acknowledge is sent again if, within this many
# seconds, a new position shows the door running on (seen live: it did).
STOP_RETRY_WAIT: Final = 3.0
# After a stop has been sent, further stops are ignored this long: a late
# advertisement of the last position must not count as the door running on.
STOP_LOCKOUT: Final = 5.0
# Where channel 3 (ventilation) takes the door, as reported by the advertisement.
VENTILATION_POSITION: Final = 11.0
# Seconds the drive keeps its light on after a run until menu 26 has been read
# (the value our SupraMatic 4 had: 60 s).
DEFAULT_AFTERGLOW: Final = 60.0
MENU_AFTERGLOW: Final = 26  # read from the drive after the first run

# Seconds for connect + challenge + command.
CONTROL_TIMEOUT: Final = 20.0
# Pairing waits up to 20 s for the drive's acknowledgement and 15 s for the key.
PAIRING_TIMEOUT: Final = 60.0

# Operating data (hours, cycles, last event) is read this many seconds after a
# run has ended - the drive is surely in reach then - and at least this often.
OPERATING_DATA_AFTER_RUN: Final = 10.0
OPERATING_DATA_INTERVAL: Final = 3600.0
# A failed read is tried once more after this many seconds (after a restart the
# Bluetooth proxies may not be connected yet).
OPERATING_DATA_RETRY: Final = 120.0
# A failed read keeps the last values (they are not wrong, only older) - until
# the last successful read is this many seconds old; then they go unavailable.
OPERATING_DATA_MAX_AGE: Final = 3 * OPERATING_DATA_INTERVAL
# Reads in the background may take longer than a command: a command cancels them.
BACKGROUND_TIMEOUT: Final = 60.0
# ... and they do not start this many seconds after a command: while connected the
# drive does not advertise, so the first positions of its run would be missed (live).
BACKGROUND_AFTER_COMMAND: Final = 15.0
# A read is tried this often in all: now and then the drive drops a request right
# away (reason 0x3b), and the next one goes through (live).
READ_ATTEMPTS: Final = 3
# How many of the last commands the measured command latency is the median of.
COMMAND_LATENCY_SAMPLES: Final = 10
