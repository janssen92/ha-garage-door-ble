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

## Verifying a release

Every release zip carries a signed build provenance attestation. Check it with the
GitHub CLI:

```sh
gh attestation verify garage_door_ble.zip --repo janssen92/ha-garage-door-ble
```
