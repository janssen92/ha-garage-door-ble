# How the drive behaves

Findings from a SupraMatic 4 (product class 2, id 1) via an ESPHome Bluetooth proxy (ESP32-C6).
Other drives with BlueSecur may differ — reports welcome.

## Advertisement (no pairing needed)

- The drive advertises its state as manufacturer data under the Bluetooth SIG company id 0x07B4 (1972).
- Position in percent: closed = 0 %, ventilation position = 11 %, open = 100 %.
- During a run the position comes live (e.g. 81 → 96 → 100 %) with `in_action=True`, afterwards `False`.
- The light has **no state** in the advertisement (on and off are byte-identical).
- The state is split into two packets: a short status packet (product, moving, low battery, …)
  in the advertisement itself and a long packet (position, maintenance, serial) as **scan response**. A passive
  scanner (Home Assistant's default for proxies) sees only the short one from a resting drive; the long one needs an
  active scan - **also during a run**: passively, a run shows only as two status packets, "moving" at the start and
  "idle" at the end, without a single position in between. A full run took 17-18 s up and 22-23 s down.
- The speed changes over a run: slow at the ends, fastest in the middle, up to 8-9 %/s up and 6 %/s down (over
  1-3 s). Recorded runs: `tests/recordings/`.
- **An idle status packet can come in the middle of a run**, between its positions, which go on right after. Only
  a position that stops changing ends a run.
- **No new status packet after a stop, nor after a run to the ventilation position**: after a stop by channel 1, and
  after a run to the ventilation position, the drive sent no "resting" status packet for many seconds (it may equal
  the one before the run, and Bluetooth reports a repeated packet only once). The position alone has to end such a run.
- With an active scan positions come several times a second, about 1-4 % apart, sometimes out of order (15 → 8 → 9).
- Also advertised: whether an admin is paired, and two bits of unclear meaning: 0x10 (named protection in the
  app) and 0x20 (named "admins can be taught"). 0x20 was read as "pairing window open", but all paired drives here
  send it permanently, also one that refused a pairing until its Bluetooth reset. The integration does not use it;
  `status_bit6` in the diagnostics shows it. Whether the drive accepts a pairing, only the drive itself can tell.

## Channels (needs the door key from pairing)

| Command | Channel | Result |
|---|---|---|
| Impulse | 1 | runs (opposite direction); during a run: stop |
| Light | 2 | toggles the light |
| Partial opening | 3 | ventilation position |
| Open | 4 | runs up |
| Close | 5 | runs down |
| Ventilation | 6 | rejected: the drive disconnects, nothing moves |

There are no channels above 6 in the protocol; the library refuses them.

- **"Close" during the closing run stops the door.** So the integration never repeats a direction while the
  door already runs that way (see the state model, `docs/adr/0003-…`).
- "Open" while closing stops, it does not reverse. "Open" on an open door does nothing.
- An impulse within the first ~2 s after "Close" was once swallowed (start-up phase).
- A run takes over the light: it switches off after the afterglow time (menu 26, e.g. 60 s), whatever it was before.
- A command over the Bluetooth proxy takes 2–4 s (connection set-up); the run starts right after.
- **A command can be dropped, the door stands**: shortly after a run the first "Close" went out without an error and
  nothing moved; a second one was taken. Without acknowledgement the command was dropped: the drive closed the link
  (reason 0x3B) without sending its gate-state notification, and the door stood.
- **A stop that got no acknowledgement, the door ran on**: the drive dropped the connection right after the impulse
  (it had just been connected for reading the operating data), and the door ran on to its end. While connected, the
  drive does not advertise: no positions come for that time.

## Pairing

- The QR code on the drive holds 29 (version 2) or 31 digits (version 3: version, product, serial number)
  plus the drive's **public** RSA key in Base64. It is not a secret in the strict sense; the secret is the
  door key the integration gets when pairing.
- Pairing by QR code works **only once**. If an admin is already paired (for example the BlueSecur app),
  the drive rejects a new registration right after the first packet, whatever its advertisement says. Only a
  **Bluetooth reset** frees it again.
- On a paired drive the Bluetooth button only turns Bluetooth off and on (symbol off / steady); it does not open a
  pairing mode, and holding it changes nothing. The flashing symbol (5-minute pairing mode) was seen only after a
  reset. Nothing in the advertisement changes in either mode, so the integration cannot tell them apart.
- The manual allows one more admin, handed out by the first one in the app ("admin key"). That would fit the
  name of status bit 0x20 ("admins can be taught") and why paired drives send it all the time - unconfirmed.
- The drive disconnects with reason `0x3b` in general (also when idle); it is not proof of wrong connection
  parameters.

### Bluetooth reset (removes all Bluetooth keys, hand transmitters stay)

1. Hold PRG for 5 s until `00` lights up.
2. Go with ▲ to menu `19`, press PRG once: `00` flashes.
3. Go with ▲ to `02` (Bluetooth). **Not `04`** — that also deletes the hand transmitters — and not `01`.
4. Hold PRG for 5 s: `02` flashes, then faster, then `19` lights up. Release.
5. Go with ▼ to `00`, press PRG once.
6. Press the Bluetooth button briefly if the Bluetooth symbol does not flash. Pairing mode lasts 5 minutes.

Check your drive's manual before doing this; menu numbers may differ between drives.
