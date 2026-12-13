# Garage Door BLE

[![Tests](https://img.shields.io/github/actions/workflow/status/janssen92/ha-garage-door-ble/test.yml?branch=main&label=tests)](https://github.com/janssen92/ha-garage-door-ble/actions/workflows/test.yml)
[![CodeQL](https://img.shields.io/github/actions/workflow/status/janssen92/ha-garage-door-ble/codeql.yml?branch=main&label=CodeQL)](https://github.com/janssen92/ha-garage-door-ble/actions/workflows/codeql.yml)
[![Coverage](https://img.shields.io/codecov/c/github/janssen92/ha-garage-door-ble?label=coverage)](https://codecov.io/gh/janssen92/ha-garage-door-ble)
[![Quality Gate](https://sonarcloud.io/api/project_badges/measure?project=janssen92_ha-garage-door-ble&metric=alert_status)](https://sonarcloud.io/summary/new_code?id=janssen92_ha-garage-door-ble)
[![CodeRabbit](https://img.shields.io/coderabbit/prs/github/janssen92/ha-garage-door-ble?label=CodeRabbit%20reviews)](https://coderabbit.ai)
[![Release](https://img.shields.io/github/v/release/janssen92/ha-garage-door-ble?include_prereleases)](https://github.com/janssen92/ha-garage-door-ble/releases)
[![HACS](https://img.shields.io/badge/HACS-custom-41BDF5)](https://hacs.xyz/docs/faq/custom_repositories/)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.10%2B-41BDF5)](https://www.home-assistant.io)
[![License](https://img.shields.io/github/license/janssen92/ha-garage-door-ble)](LICENSE)

🇩🇪 [Deutsch](README.de.md)

Home Assistant integration for garage door drives with **Hörmann BlueSecur** Bluetooth
(tested with SupraMatic 4): local, without the app and without a cloud.

> This project is not affiliated with, endorsed by or connected to Hörmann.
> Hörmann, BlueSecur and SupraMatic are trademarks of their respective owners and are used here only to
> describe compatibility.

## Features

Without pairing (from the drive's Bluetooth advertisement):

- Position, moving, maintenance, vacation and emergency mode
- The position comes only as a scan response, which Home Assistant's mostly passive Bluetooth scanning does not
  request. So the integration asks for active scans: during every run, after start-up, every 5 min (adjustable
  under *Configure*, with the trade-offs explained there) and on the "Query position" button.
- **Open-door alarm** per door: hint while ventilating, warning after 2 min, alarm after 5 min, repeated every
  5 min until acknowledged or closed. All adjustable per door, survives restarts. While the drive is not heard
  (after a restart, out of reach) the level is unknown and nothing goes out.

After pairing (QR code of the drive, directly in the setup dialog):

- Cover with open, close and stop. A state model makes sure that e.g. a second "close" does not stop the door
  ([why](docs/adr/0003-eigenes-zustandsmodell-fuer-tor-und-licht.md)).
- Ventilation position, light
- Operating hours, door cycles, last event

Notifications come from a blueprint: [`tor_offen.yaml`](blueprints/automation/garage_door_ble/tor_offen.yaml)
(HA companion app and/or Telegram, with "acknowledge" and, if paired, "close" buttons and feedback).

## Card and dashboard

The integration brings its own card and loads it itself, no resource to add:

```yaml
type: custom:garage-door-ble-card   # up to 5 doors; without `devices` the first 5
devices: [<device id>, <device id>]  # optional, in this order
```

Per door: state, position, light, open-door level and an *Acknowledge* button during a warning or alarm. A door
that is not paired yet shows a link to pairing. The card does not move doors. Doors can be picked in the card
editor; texts follow the language of your user profile. Right after installing, reload the page once (companion
app: reset the frontend cache in its settings).

A whole dashboard, built from the integration's devices (cards, alarm settings, operating data):
*Settings → Dashboards → Add dashboard → New dashboard from scratch*, then in its raw configuration editor:

```yaml
strategy:
  type: custom:garage-door-ble
```

## Privacy

The drive broadcasts whether the door is open, and its position, unencrypted to anyone in Bluetooth range –
with or without this integration. Controlling it needs the pairing key. Details in [SECURITY.md](SECURITY.md).

## Requirements

- Home Assistant 2026.10 or newer
- Bluetooth in reach of the garage, best an **ESPHome Bluetooth proxy** (ESP32) in the garage.
  Pairing and commands need an active connection (`bluetooth_proxy: active: true`).

## Installation

1. HACS → ⋮ → *Custom repositories* → `https://github.com/janssen92/ha-garage-door-ble`, type *Integration*.
2. Install *Garage Door BLE*, restart Home Assistant.
3. The drives show up under *Settings → Devices & services → Discovered*. Or add the integration by hand: it
   checks for Bluetooth and drives in range, then you move the door with its remote control and Home Assistant
   picks the drive that reports the movement.

## Pairing

The drive accepts only **one** pairing by QR code. If the BlueSecur app is already paired, do a Bluetooth reset
first (the setup dialog explains it, details in [docs/drive.md](docs/drive.md)). Then enter the text of the QR
code on the drive within the 5-minute pairing window.

## Development

Python ≥ 3.14.2:

```
uv sync
uv run ruff check . && uv run ruff format --check .
uv run sh scripts/mypy.sh
npm ci && npm run typecheck && npm test   # the card
uv run pytest
```

- `custom_components/garage_door_ble/`: the integration, with `drive_lib/` (protocol, crypto, BLE client, no HA)
- `cli/garage_door_ble_cli/`: CLI on the same library, via a local adapter or an ESPHome proxy (`--proxy`)
- `custom_components/garage_door_ble/frontend/`: the card, plain JavaScript checked by `tsc --strict`
- `tests/`: tests, mostly against a simulated drive

## Credits

Protocol library and the first integration by Daniel Glaser
([the78mole/hoermoles-ble](https://github.com/the78mole/hoermoles-ble),
[the78mole/hoermoles-ble-homeassistant](https://github.com/the78mole/hoermoles-ble-homeassistant)), MIT.
This project is MIT licensed as well, see [LICENSE](LICENSE).
