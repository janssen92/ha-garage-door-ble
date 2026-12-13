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

🇬🇧 [English](README.md)

Home-Assistant-Integration für Garagentorantriebe mit **Hörmann BlueSecur**-Bluetooth
(getestet mit SupraMatic 4): lokal, ohne App und ohne Cloud.

> Dieses Projekt ist nicht mit Hörmann verbunden und wird von Hörmann weder unterstützt noch geprüft.
> Hörmann, BlueSecur und SupraMatic sind Marken ihrer jeweiligen Inhaber und werden hier nur verwendet,
> um anzugeben, mit welchen Antrieben die Integration funktioniert.

## Funktionen

Ohne Koppeln (aus dem Bluetooth-Advertisement des Antriebs):

- Position, fährt, Wartung, Urlaubs- und Notbetrieb
- **Alarm „Tor offen“** je Tor: Hinweis beim Lüften, Warnung nach 2 min, Alarm nach 5 min, alle 5 min wiederholt,
  bis quittiert oder zu. Alles je Tor einstellbar, übersteht Neustarts. Solange der Antrieb nicht zu hören ist
  (nach einem Neustart, außer Reichweite), ist die Stufe unbekannt und es geht nichts raus.

Nach dem Koppeln (QR-Code des Antriebs, direkt im Einrichtungsdialog):

- Cover mit Auf, Zu und Stopp. Ein Zustandsmodell sorgt z. B. dafür, dass ein zweites „Zu“ das Tor nicht anhält
  ([warum](docs/adr/0003-eigenes-zustandsmodell-fuer-tor-und-licht.md)).
- Lüftungsstellung, Licht
- Betriebsstunden, Torzyklen, letztes Ereignis

Benachrichtigungen kommen aus einem Blueprint: [`tor_offen.yaml`](blueprints/automation/garage_door_ble/tor_offen.yaml)
(HA-App und/oder Telegram, mit den Knöpfen „Quittieren“ und, wenn gekoppelt, „Schließen“ mit Rückmeldung).

## Karte und Dashboard

Die Integration bringt eine eigene Karte mit und lädt sie selbst, eine Ressource muss man nicht anlegen:

```yaml
type: custom:garage-door-ble-card   # bis zu 5 Tore; ohne `devices` die ersten 5
devices: [<Geräte-ID>, <Geräte-ID>]  # optional, in dieser Reihenfolge
```

Je Tor: Zustand, Position, Licht, Offen-Stufe und bei Warnung oder Alarm ein Knopf *Quittieren*. Ein noch nicht
gekoppeltes Tor zeigt einen Link zum Koppeln. Die Karte fährt keine Tore. Die Tore lassen sich im Karten-Editor
wählen; die Texte folgen der Sprache im Benutzerprofil. Direkt nach der Installation die Seite einmal neu laden
(Companion-App: in deren Einstellungen den Frontend-Cache zurücksetzen).

Ein ganzes Dashboard aus den Geräten der Integration (Karten, Alarm-Einstellungen, Betriebsdaten):
*Einstellungen → Dashboards → Dashboard hinzufügen → Neues Dashboard von Grund auf*, dann im Rohkonfigurationseditor:

```yaml
strategy:
  type: custom:garage-door-ble
```

## Privatsphäre

Der Antrieb sendet unverschlüsselt an jeden in Bluetooth-Reichweite, ob das Tor offen ist und wo es steht – mit
oder ohne diese Integration. Steuern lässt es sich nur mit dem Tor-Schlüssel. Mehr in [SECURITY.md](SECURITY.md).

## Voraussetzungen

- Home Assistant 2026.10 oder neuer
- Bluetooth in Reichweite der Garage, am besten ein **ESPHome-Bluetooth-Proxy** (ESP32) in der Garage.
  Koppeln und Befehle brauchen eine aktive Verbindung (`bluetooth_proxy: active: true`).

## Installation

1. HACS → ⋮ → *Benutzerdefinierte Repositories* → `https://github.com/janssen92/ha-garage-door-ble`, Typ *Integration*.
2. *Garage Door BLE* installieren, Home Assistant neu starten.
3. Die Antriebe erscheinen unter *Einstellungen → Geräte & Dienste → Entdeckt*. Oder die Integration von Hand
   hinzufügen: Sie prüft Bluetooth und Antriebe in Reichweite, dann fährst du das Tor mit dem Handsender, und Home
   Assistant nimmt den Antrieb, der die Bewegung meldet.

## Koppeln

Der Antrieb nimmt per QR-Code nur **eine** Kopplung an. Ist die BlueSecur-App schon gekoppelt, zuerst einen
Bluetooth-Reset machen (der Einrichtungsdialog erklärt ihn, Details in [docs/drive.md](docs/drive.md)).
Dann den Text des QR-Codes am Antrieb innerhalb des 5-minütigen Kopplungsfensters eingeben.

## Herkunft und Lizenz

Protokoll-Bibliothek und erste Integration von Daniel Glaser
([the78mole/hoermoles-ble](https://github.com/the78mole/hoermoles-ble),
[the78mole/hoermoles-ble-homeassistant](https://github.com/the78mole/hoermoles-ble-homeassistant)), MIT.
Dieses Projekt steht ebenfalls unter MIT, siehe [LICENSE](LICENSE).
