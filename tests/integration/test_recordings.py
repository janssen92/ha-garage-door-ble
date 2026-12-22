"""Runs of a real drive (tests/recordings), replayed packet by packet against the door's state model."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import NamedTuple
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.garage_door_ble.const import CHANNEL_IMPULSE
from custom_components.garage_door_ble.controller import Sent
from custom_components.garage_door_ble.drive_lib.advertisement import LONG_PACKET_MIN_LEN

from .conftest import inject, state_of

RECORDINGS = Path(__file__).parent.parent / "recordings"
COVER = "cover.garage"
STEP = 0.25  # s: time also passes between the packets
IMPULSE_LATENCY = 1.0  # s from the last check to the impulse reaching the drive; not measured


class Packet(NamedTuple):
    t: float
    payload: bytes

    @property
    def position(self) -> float | None:
        return self.payload[1] / 2 if len(self.payload) >= LONG_PACKET_MIN_LEN else None

    @property
    def status_moving(self) -> bool:
        return self.position is None and bool(self.payload[2] & 0x40)


def recording(name: str) -> list[Packet]:
    lines = (RECORDINGS / f"{name}.jsonl").read_text().splitlines()
    return [Packet(row["t"], bytes.fromhex(row["payload"])) for row in map(json.loads, lines)]


def position_at(packets: list[Packet], t: float) -> float:
    """Where the door really was, between the packets in a straight line."""
    seen = [(p.t, p.position) for p in packets if p.position is not None]
    # In the order received: several packets can carry the same time.
    before = next((s for s in reversed(seen) if s[0] <= t), seen[0])
    after = next((s for s in seen if s[0] > t), seen[-1])
    if after[0] <= before[0]:
        return before[1]
    return before[1] + (after[1] - before[1]) * (t - before[0]) / (after[0] - before[0])


class Replay:
    """Time and packets of a recording; only a stop may go out to the drive, into `sent`."""

    def __init__(self, hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
        self._hass = hass
        self._freezer = freezer
        self.sent: list[int] = []

    async def send(self, channel: int, still_wanted: Callable[[], bool] | None = None) -> Sent:
        if still_wanted is not None and not still_wanted():
            return Sent.WITHDRAWN
        # Failing here, not on `sent`: the clock stands, so the model would wait forever for the run to start.
        assert channel == CHANNEL_IMPULSE, f"channel {channel} went out during the run"
        self.sent.append(channel)
        return Sent.ACKNOWLEDGED

    async def play(self, packets: list[Packet], until: float | None = None) -> AsyncIterator[float]:
        """Yields the time after each step and each packet."""
        now = 0.0
        end = packets[-1].t if until is None else until
        moments: Iterator[Packet | None] = iter([*(p for p in packets if p.t <= end), None])
        for packet in moments:
            due = end if packet is None else packet.t
            while now < due:
                step = min(STEP, due - now)
                now += step
                self._freezer.tick(step)
                async_fire_time_changed(self._hass)
                await self._hass.async_block_till_done()
                yield now
            if packet is not None:
                inject(self._hass, packet.payload)
                await self._hass.async_block_till_done()
                yield now

    @property
    def cover(self) -> str:
        return state_of(self._hass, COVER).state

    async def press(self, service: str) -> None:
        await self._hass.services.async_call("cover", service, {"entity_id": COVER}, blocking=True)


@pytest.fixture
async def replay(
    hass: HomeAssistant,
    entry_with_key: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> AsyncIterator[Replay]:
    playing = Replay(hass, freezer)
    with patch(
        "custom_components.garage_door_ble.controller.DriveController.async_send_channel", side_effect=playing.send
    ):
        assert await hass.config_entries.async_setup(entry_with_key.entry_id)
        await hass.async_block_till_done()
        yield playing


FULL_RUNS = [("open-fully", "opening", "open", 100.0), ("close-fully", "closing", "closed", 0.0)]


@pytest.mark.parametrize(("name", "running", "arrived", "end"), FULL_RUNS)
@pytest.mark.observed("docs/drive.md: Advertisement - during a run the position comes live (tests/recordings)")
async def test_a_recorded_run_is_shown_from_start_to_end(
    replay: Replay, name: str, running: str, arrived: str, end: float
) -> None:
    """One direction all the way, no flicker through "open", and the end within 2 s."""
    packets = recording(name)
    positions = [p for p in packets if p.position is not None]
    known = next(p.t for p in positions if p.position != positions[0].position)
    at_end = next(p.t for p in positions if p.position == end)
    async for now in replay.play(packets):
        if known < now < at_end:
            assert replay.cover == running, now
        elif now > at_end + 2:
            assert replay.cover == arrived, now


@pytest.mark.parametrize(("name", "running", "arrived", "end"), FULL_RUNS)
@pytest.mark.observed("docs/drive.md: Channels - Close during the closing run stops, Open while closing stops")
async def test_no_direction_goes_out_during_a_recorded_run(
    replay: Replay, name: str, running: str, arrived: str, end: float
) -> None:
    packets = recording(name)
    at_end = next(p.t for p in packets if p.position == end)
    async for now in replay.play(packets, until=at_end - 0.01):
        if now == 0:
            continue  # before the first packet has been dealt with
        for service in ("open_cover", "close_cover"):
            with pytest.raises(HomeAssistantError):
                await replay.press(service)


def stop_moments() -> Iterator[tuple[str, float, float]]:
    for name, _, _, end in FULL_RUNS:
        packets = recording(name)
        at_end = next(p.t for p in packets if p.position == end)
        for seconds in range(1, int(at_end) + 3):
            yield name, float(seconds), end


@pytest.mark.parametrize(("name", "pressed", "end"), stop_moments())
@pytest.mark.assumed("the runs are recorded, but how long the impulse takes (IMPULSE_LATENCY) is not measured")
async def test_a_stop_reaches_the_recorded_run_before_its_end(
    replay: Replay, name: str, pressed: float, end: float
) -> None:
    """An impulse that comes in once the door has arrived starts it again. In the middle of the run it must go out."""
    packets = recording(name)
    async for _ in replay.play(packets, until=pressed):
        pass
    await replay.press("stop_cover")
    if position_at(packets, pressed + IMPULSE_LATENCY) == end:
        assert replay.sent == []
    elif 20 <= position_at(packets, pressed) <= 80:
        assert replay.sent == [CHANNEL_IMPULSE]


@pytest.mark.observed(
    "docs/drive.md: Advertisement - passively, a run shows only as two status packets (tests/recordings)"
)
async def test_a_recorded_run_without_positions_takes_no_direction(replay: Replay) -> None:
    """Which way it goes is not known; that it runs is."""
    packets = recording("status-packets-only")
    start = next(p.t for p in packets if p.status_moving)
    async for now in replay.play(packets, until=packets[-1].t - 0.01):
        if now > start:
            for service in ("open_cover", "close_cover"):
                with pytest.raises(HomeAssistantError):
                    await replay.press(service)


@pytest.mark.assumed("packets with the same time are taken in the order received")
def test_the_last_of_several_packets_at_once_is_where_the_door_is() -> None:
    packets = [Packet(1.0, bytes([0, 2 * position]) + bytes(15)) for position in (94, 93)]
    assert position_at(packets, 1.0) == 93
