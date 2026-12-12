# Garage Door BLE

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
