# hoermann-ha-integration

Home-Assistant-Integration für Hörmann-Garagentorantriebe mit BlueSecur-Bluetooth (SupraMatic Serie 4),
installierbar über HACS aus diesem Repo (Ziel: Koppeln direkt in HA, Cover mit Richtungsbefehlen,
Zusatzsensoren; aktuell: Sensoren aus dem Advertisement). Basiert auf `the78mole/hoermoles-ble` und `the78mole/hoermoles-ble-homeassistant` (MIT).

Status: in Arbeit – siehe Issues (Spec: #2).

## Alarm „Tor offen“

Jedes Tor, auch ohne Koppeln, hat:

- Sensor **Stufe „Tor offen“**: `Zu` · `Lüften` · `Offen` · `Warnung` · `Alarm` (Attribute `since`, `acknowledged`)
- Ereignis **Meldung „Tor offen“**: `ventilating` (Hinweis), `warning`, `alarm`, `repeat`, `acknowledged`, `cleared`
- Knopf **Alarm quittieren**: keine Wiederholungen mehr, bis das Tor zu ist
- Einstellungen am Gerät: Warnung nach (2 min), Alarm nach (5 min), Wiederholung (5 min, 0 = keine),
  Lüften bis (15 %), Hinweis beim Lüften (an)

Bis „Lüften bis“ gilt das Tor nicht als offen. Der Zeitlauf zählt ab dem Öffnen und übersteht einen Neustart.

Benachrichtigungen schickt die Integration nicht selbst. Dafür gibt es den Blueprint
[`blueprints/automation/garage_door_ble/tor_offen.yaml`](blueprints/automation/garage_door_ble/tor_offen.yaml)
(HA-App und/oder Telegram, Knöpfe „Quittieren“ und bei gekoppeltem Tor „Schließen“ mit Rückmeldung).
Import in HA: *Einstellungen → Automationen & Szenen → Blueprints → Blueprint importieren* mit dem Link zur Datei.

## Aufbau

- `custom_components/garage_door_ble/` – HA-Integration (Domain `garage_door_ble`)
  - `drive_lib/` – Protokoll, Krypto, BLE-Client (ohne HA-Abhängigkeit)
- `cli/garage_door_ble_cli/` – CLI auf derselben Lib, über lokalen Adapter oder ESPHome-BT-Proxy (`--proxy`):
  `PYTHONPATH=cli python -m garage_door_ble_cli --help`
- `tests/{lib,cli,integration}` – Tests
- `docs/` – Befunde (`befunde.md`), ADRs, `tools/koppeln.sh` – Koppeln per CLI (verdeckte QR-Eingabe)

## Entwicklung

Python ≥ 3.14.2 (auf der VM im Docker `python:3.14-slim`, `--memory=1500m`):

```
uv sync
uv run ruff check . && uv run ruff format --check .
uv run pytest        # Abdeckung ≥ 80 %
```

Herkunft: Import aus `janssen92/hoermann-door-driver-ble` @ `b061e1e` und
`janssen92/hoermann-ble-homeassistant-integration` @ `e8187b2` (ADR 0001). Lizenz MIT, © Daniel Glaser.
