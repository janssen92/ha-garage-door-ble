# hoermann-ha-integration

Home-Assistant-Integration für Hörmann-Garagentorantriebe mit BlueSecur-Bluetooth (SupraMatic Serie 4),
installierbar über HACS aus diesem Repo (Ziel: Koppeln direkt in HA, Cover mit Richtungsbefehlen,
Zusatzsensoren; aktuell: Sensoren aus dem Advertisement). Basiert auf `the78mole/hoermoles-ble` und `the78mole/hoermoles-ble-homeassistant` (MIT).

Status: in Arbeit – siehe Issues (Spec: #2).

## Aufbau

- `custom_components/hoermann_ble/` – HA-Integration (Domain `hoermann_ble`)
  - `hoermann_lib/` – Protokoll, Krypto, BLE-Client (ohne HA-Abhängigkeit)
- `cli/hoermann_ble_cli/` – CLI auf derselben Lib, über lokalen Adapter oder ESPHome-BT-Proxy (`--proxy`):
  `PYTHONPATH=cli python -m hoermann_ble_cli --help`
- `tests/{lib,cli,integration}` – Tests
- `docs/` – Befunde (`hoermann-ble.md`), ADRs, `tools/koppeln.sh` – Koppeln per CLI (verdeckte QR-Eingabe)

## Entwicklung

Python ≥ 3.14.2 (auf der VM im Docker `python:3.14-slim`, `--memory=1500m`):

```
uv sync
uv run ruff check . && uv run ruff format --check .
uv run pytest        # Abdeckung ≥ 80 %
```

Herkunft: Import aus `janssen92/hoermann-door-driver-ble` @ `b061e1e` und
`janssen92/hoermann-ble-homeassistant-integration` @ `e8187b2` (ADR 0001). Lizenz MIT, © Daniel Glaser.
