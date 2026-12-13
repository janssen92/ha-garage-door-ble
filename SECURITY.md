# Security policy

This integration controls garage doors. Please treat anything that could open a door
without authorisation, or leak the pairing key, as a security issue.

## Reporting a vulnerability

Report it **privately** via GitHub:
[Security → Report a vulnerability](https://github.com/janssen92/ha-garage-door-ble/security/advisories/new).
Please do not open a public issue.

You can expect a first answer within a week. Once a fix is released, the advisory is
published with credit to you (unless you prefer otherwise).

## Supported versions

Only the latest release gets fixes.

## What to leave out of reports and issues

Never post the QR code text of your drive, the pairing key or unredacted debug logs.
The diagnostics download of the integration redacts these values and is the safe way
to share details.

## Known limitations

These follow from how the drive works and are not treated as vulnerabilities:

- **The drive's Bluetooth advertisement is not authenticated.** Position, movement and status come
  from it, so anyone in Bluetooth range can fake them for a while (until the real drive is heard again).
  Effects: wrong sensor values, an open-door alarm that stays quiet or goes off by mistake, or a command
  that the state model rejects or ignores. Commands themselves are authenticated with the pairing key; a
  faked advertisement can't make the integration send anything the user did not ask for. Don't rely on
  the open-door alarm as a security system.
- **Anyone in Bluetooth range can see the door's state.** The drive broadcasts its status, and its position
  on an active scan, unencrypted to everybody; the BlueSecur app relies on that. Any phone with a Bluetooth
  scanner nearby can tell whether a door is open and when it moves, and the drive's fixed Bluetooth address
  makes it recognisable over time. This integration only reads what is broadcast anyway. Controlling the
  door still needs the pairing key. The only way to stop the broadcast is to switch the drive's Bluetooth
  off, which also ends the app and this integration.
- **Stop is an impulse.** The drive has no separate stop channel, and on a resting door the impulse starts
  a run. The integration sends it only while the door is seen moving and not about to arrive; a faked or
  lost advertisement can defeat that check (see above).
- **Blueprint buttons.** Telegram buttons only count from the configured chat. Buttons in the companion
  app come in as events from the apps registered with your Home Assistant; every such app can press them.

## Verifying a release

Every release zip carries a signed build provenance attestation. Check it with the
GitHub CLI:

```sh
gh attestation verify garage_door_ble.zip --repo janssen92/ha-garage-door-ble
```
