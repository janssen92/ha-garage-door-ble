# Eigenes Zustandsmodell für Tor und Licht

HA sendet nicht jeden Befehl direkt an den Antrieb. Ein eigenes Zustandsmodell entscheidet, ob ein Befehl gerade Sinn ergibt. Grund sind die Messungen an Tor 1 (11.12.2026, `docs/hoermann-ble.md`): Derselbe Kanal wirkt je nach Lage verschieden. Ein zweites „Zu“ während der Zu-Fahrt stoppt das Tor, ein Impuls vor Fahrtbeginn wird verschluckt, und das Licht hat keinen Status.

## Tor

Grundlage ist das Advertisement: Position in % und „fährt“.

| Zustand | Auf (Kanal 4) | Zu (Kanal 5) | Stopp | Lüften (Kanal 3) |
|---|---|---|---|---|
| zu (0 %) | ja | – | – | ja |
| teiloffen, steht | ja | ja | – | ja |
| offen (100 %) | – | ja | – | ja |
| fährt | – | – | ja | – |

- Impuls ist kein Knopf. Er dient nur als Stopp-Befehl, weil dafür live geprüft.
- Stopp wird erst gesendet, wenn die Fahrt bestätigt ist („fährt“ frisch aus dem Advertisement). Wird Stopp direkt nach Auf/Zu gedrückt, wartet HA auf diese Bestätigung, höchstens bis zu einer Grenze. Ist die Fahrt bis dahin zu Ende oder nicht bestätigt, wird der Stopp verworfen. Sonst würde ein Impuls das stehende Tor wieder starten.
- Befehle während der Fahrt außer Stopp werden verworfen. Je Antrieb läuft immer nur ein Befehl.
- Kanal 6 und Impuls als Knopf entfallen.

## Licht

- Schalter mit von HA angenommenem Zustand: An/Aus = Kanal 2, schaltet um.
- Fährt das Tor, gilt das Licht als an. Nach Fahrtende plus Nachleuchtdauer (Menü 26, vom Antrieb gelesen) gilt es als aus.
- „Licht nach der Fahrt wieder einschalten“ erst bei Bedarf.

## Considered Options

- Befehle ungefiltert durchreichen: verworfen, Doppelklick hält das Tor auf halber Höhe an.
- Stopp über die Gegenrichtung: verworfen, nur „Auf während Zu-Fahrt“ ist geprüft.

## Consequences

- Hält jemand das Tor per Handsender oder Taster an, merkt HA das nur über das Advertisement. Die Freigabe der Knöpfe folgt also der Position, nicht dem letzten eigenen Befehl.
- Der Lichtzustand kann falsch sein, wenn das Licht am Antrieb oder per Handsender geschaltet wird.
