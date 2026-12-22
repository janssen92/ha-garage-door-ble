# Notes for agents (and humans)

Setup, checks and pull-request rules: [CONTRIBUTING.md](CONTRIBUTING.md). How the drive behaves:
[docs/drive.md](docs/drive.md). Why the door has its own state model: [ADR 0003](docs/adr/).

## Tests are evidence – never weaken them silently

The drive's Bluetooth advertisement is lossy and its behaviour odd in places. Fixing one live symptom can easily
break the fix for another one seen before. The tests of the door's behaviour are what keeps those fixes, so each one
says where its expectation comes from, with exactly one marker:

| Marker | Meaning | May it change? |
|---|---|---|
| `@pytest.mark.observed("<source>")` | Reproduces what a real drive did. Source: a section of `docs/drive.md`. | **No.** Not deleted, skipped, loosened, nor given another expectation to make a change pass. |
| `@pytest.mark.decided("<source>")` | A design decision (ADR, maintainer's request), not a fact about the drive. | Only on the maintainer's explicit decision. |
| `@pytest.mark.assumed("<reason>")` | A guess: review finding, "could happen", a number nobody measured. | Yes, when an observation contradicts it – it then becomes `observed`. |

`tests/integration/test_door.py` and `test_init.py` refuse to run a test without one of these markers.
A pull request that changes or removes an observed test or a recorded run (`tests/recordings/`) fails the check
*Observed tests*
(`scripts/observed_guard.py`) until the maintainer adds the label `test-change-approved`.

Rules:

1. **An observed test that fails means the change is wrong.** If the observation itself is doubted, stop and ask the
   maintainer; a changed observation is recorded in `docs/drive.md` first, the test follows it.
2. **Every change to an existing test is shown, never buried among new ones:** expectation, input, timing, marker,
   deletion or skip. List each under *Changed tests* in the pull request (name, before → after, why, marker) and tell
   the maintainer in the conversation before it is committed. Adding tests needs no announcement.
3. **A bug seen live first gets a test that replays it and fails**, marked `observed`, with the finding added to
   `docs/drive.md`. Then the fix.
4. **Numbers come from measurements.** A timing or speed constant names its source next to it (`docs/drive.md`); an
   unmeasured one says so, and tests that depend on its exact value are `assumed`.
5. **Look for the cause, not the next tweak.** Before changing a constant or adding a special case for a live
   symptom, check whether an earlier fix in the same area points to a common cause.

Real device data stays out of the tests and `docs/drive.md`: no Bluetooth addresses, serial numbers, QR texts, keys,
or dates and times of real runs.
