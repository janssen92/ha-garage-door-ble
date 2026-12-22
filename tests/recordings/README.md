# Recorded runs

What a real drive (SupraMatic 4) advertised during a run, as Home Assistant received it through an ESP32 proxy.
`tests/integration/test_recordings.py` replays every file against the door's state model.

| File | Run |
|---|---|
| `open-fully.jsonl` | opens from closed to 100 % in 16.8 s |
| `close-fully.jsonl` | closes from open to 0 % in 23.3 s |
| `status-packets-only.jsonl` | rests at 0 %, then runs for 13 s with no position at all; the direction is not known |

One line per packet: `t` in seconds since the first one, `payload` the manufacturer data in hex, without the company
id. The serial number (last 8 bytes of the 17-byte packet) is made up; every other byte is as received. Never add an
address, a serial number or the date of a run.
