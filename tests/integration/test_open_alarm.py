"""Alarm "Tor offen": the pure escalation, then the entities in HA."""

from __future__ import annotations

import asyncio
import shutil
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, async_mock_service

from custom_components.garage_door_ble.open_alarm import (
    STORAGE_VERSION,
    AlarmEvent,
    AlarmSettings,
    AlarmState,
    Level,
    Phase,
    acknowledge,
    advance,
    from_stored,
    level,
    migrate_stored,
    next_deadline,
    to_stored,
)

from .conftest import ADDRESS, inject, long_packet, service_info, short_packet, state_of

S = AlarmSettings()  # warning 120 s, alarm 300 s, repeat 300 s, ventilating up to 15 %
E = AlarmEvent


def run(
    steps: list[tuple[float, float | None]], settings: AlarmSettings = S
) -> tuple[AlarmState, list[tuple[float, E]]]:
    """Feeds (time, position) and collects (time, event)."""
    state, seen = AlarmState(), []
    for now, position in steps:
        state, events = advance(state, position, now, settings)
        seen += [(now, event) for event in events]
    return state, seen


# -- escalation -------------------------------------------------------------------


def test_open_door_warns_alarms_and_repeats() -> None:
    _, seen = run([(0, 100), (119, 100), (120, 100), (299, 100), (300, 100), (599, 100), (600, 100), (900, 100)])
    assert seen == [(120, E.WARNING), (300, E.ALARM), (600, E.REPEAT), (900, E.REPEAT)]


def test_closed_door_stays_quiet() -> None:
    state, seen = run([(0, 0), (10_000, 0)])
    assert seen == []
    assert level(state, 10_000, S) is Level.CLOSED


@pytest.mark.parametrize(
    ("position", "phase"), [(0, Phase.CLOSED), (11, Phase.VENTILATING), (15, Phase.VENTILATING), (15.5, Phase.OPEN)]
)
def test_ventilating_up_to_the_threshold(position: float, phase: Phase) -> None:
    state, _ = run([(0, position)])
    assert state.phase is phase


def test_ventilating_gives_one_hint_and_no_alarm() -> None:
    state, seen = run([(0, 11), (120, 11), (300, 11), (10_000, 11)])
    assert seen == [(120, E.VENTILATING)]
    assert level(state, 10_000, S) is Level.VENTILATING


def test_ventilating_hint_can_be_switched_off() -> None:
    _, seen = run([(0, 11), (10_000, 11)], AlarmSettings(ventilation_hint=False))
    assert seen == []


def test_opening_further_starts_the_clock_when_it_leaves_ventilation() -> None:
    _, seen = run([(0, 11), (1000, 100), (1119, 100), (1120, 100)], AlarmSettings(ventilation_hint=False))
    assert seen == [(1120, E.WARNING)]


def test_closing_clears_and_reopening_starts_over() -> None:
    _, seen = run([(0, 100), (120, 100), (130, 0), (200, 100), (320, 100)])
    assert seen == [(120, E.WARNING), (130, E.CLEARED), (320, E.WARNING)]


def test_closing_before_any_message_clears_nothing() -> None:
    _, seen = run([(0, 100), (60, 0)])
    assert seen == []


def test_down_to_ventilation_clears_the_alarm() -> None:
    _, seen = run([(0, 100), (300, 100), (310, 11), (430, 11)])
    assert seen == [(300, E.ALARM), (310, E.CLEARED), (430, E.VENTILATING)]


def test_unknown_position_keeps_the_phase_and_the_clock() -> None:
    _, seen = run([(0, 100), (100, None), (300, None)])
    assert seen == [(300, E.ALARM)]


def test_unknown_from_the_start_is_no_level() -> None:
    state, seen = run([(0, None), (1000, None)])
    assert (seen, level(state, 1000, S)) == ([], None)


def test_after_a_restart_only_one_message_no_burst() -> None:
    restored = AlarmState(phase=Phase.OPEN, since=0)
    state, events = advance(restored, 100, 1000, S)  # warning, alarm and two repeats missed
    assert events == [E.ALARM]
    assert next_deadline(state, 1000, S) == 1200  # the grid stays: 300 + 3 * 300
    state, events = advance(state, 100, 1200, S)
    assert events == [E.REPEAT]


def test_no_repetition() -> None:
    settings = AlarmSettings(repeat=None)
    state, seen = run([(0, 100), (120, 100), (300, 100), (10_000, 100)], settings)
    assert [event for _, event in seen] == [E.WARNING, E.ALARM]
    assert next_deadline(state, 10_000, settings) is None


# -- acknowledging ------------------------------------------------------------------


def test_acknowledge_stops_further_messages_until_closed() -> None:
    state, _ = run([(0, 100), (300, 100)])
    state, events = acknowledge(state)
    assert events == [E.ACKNOWLEDGED]
    state, events = advance(state, 100, 10_000, S)
    assert events == []
    assert level(state, 10_000, S) is Level.ALARM  # the level still tells the truth
    assert acknowledge(state) == (state, [])  # twice is once
    state, events = advance(state, 0, 10_001, S)
    assert events == [E.CLEARED]


def test_acknowledge_before_the_warning_means_left_open_on_purpose() -> None:
    state, _ = run([(0, 100)])
    state, _ = acknowledge(state)
    state, events = advance(state, 100, 1000, S)
    assert events == []


@pytest.mark.parametrize("position", [0, 11, None])
def test_nothing_to_acknowledge_unless_open(position: float | None) -> None:
    state, _ = run([(0, position)])
    assert acknowledge(state) == (state, [])


# -- timer ----------------------------------------------------------------------------


def test_next_deadline() -> None:
    open_ = AlarmState(phase=Phase.OPEN, since=0)
    assert next_deadline(open_, 0, S) == 120
    assert next_deadline(open_, 120, S) == 300
    assert next_deadline(AlarmState(phase=Phase.OPEN, since=0, warned=True, alarms_sent=1), 300, S) == 600
    acknowledged = AlarmState(phase=Phase.OPEN, since=0, warned=True, alarms_sent=1, acknowledged=True)
    assert next_deadline(acknowledged, 300, S) is None
    assert next_deadline(acknowledged, 100, S) == 120  # the level still changes
    assert next_deadline(AlarmState(phase=Phase.VENTILATING, since=0), 0, S) == 120
    assert next_deadline(AlarmState(phase=Phase.VENTILATING, since=0, hinted=True), 0, S) is None
    assert next_deadline(AlarmState(phase=Phase.CLOSED, since=0), 0, S) is None
    assert next_deadline(AlarmState(), 0, S) is None


def test_stored_round_trip_and_broken_data() -> None:
    settings, state = AlarmSettings(warning_after=60, ventilation_hint=False), AlarmState(Phase.OPEN, 5, warned=True)
    assert from_stored(to_stored(settings, state)) == (settings, state)
    assert from_stored(None) == (AlarmSettings(), AlarmState())
    assert from_stored({"settings": {"nonsense": 1}}) == (AlarmSettings(), AlarmState())
    assert from_stored({"state": {"phase": "ajar"}}) == (AlarmSettings(), AlarmState())


def test_version_1_data_is_migrated() -> None:
    old = {"settings": {"repeat": 0, "warning_after": 60}, "state": {"phase": "open", "since": 5, "alarms": 2}}
    settings, state = from_stored(migrate_stored(1, old))
    assert settings == AlarmSettings(repeat=None, warning_after=60)
    assert state == AlarmState(Phase.OPEN, 5, alarms_sent=2)
    repeating = {"settings": {"repeat": 600}, "state": {}}
    assert from_stored(migrate_stored(1, repeating))[0] == AlarmSettings(repeat=600)
    assert migrate_stored(2, old) == old


@pytest.mark.parametrize("broken", [None, [], "x", 3])
def test_broken_version_1_data_gives_the_defaults(broken: object) -> None:
    assert from_stored(migrate_stored(1, {"settings": broken, "state": broken})) == (AlarmSettings(), AlarmState())


# -- in Home Assistant -------------------------------------------------------------------


def entity_id(hass: HomeAssistant, platform: str, key: str) -> str:
    found = er.async_get(hass).async_get_entity_id(platform, "garage_door_ble", f"{ADDRESS}_{key}")
    assert found is not None
    return found


def tick(hass: HomeAssistant, freezer: Any, seconds: float) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_open_door_escalates_in_ha(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    await setup(hass, entry_with_key)
    level_id, event_id = entity_id(hass, "sensor", "open_level"), entity_id(hass, "event", "open_alarm")
    assert state_of(hass, level_id).state == "unknown"

    inject(hass, long_packet(position=100))
    await hass.async_block_till_done()
    assert state_of(hass, level_id).state == "open"

    tick(hass, freezer, 120)
    await hass.async_block_till_done()
    assert state_of(hass, level_id).state == "warning"
    assert state_of(hass, event_id).attributes["event_type"] == "warning"

    tick(hass, freezer, 180)
    await hass.async_block_till_done()
    assert state_of(hass, level_id).state == "alarm"
    assert state_of(hass, event_id).attributes["event_type"] == "alarm"
    assert state_of(hass, event_id).attributes["level"] == "alarm"

    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id(hass, "button", "acknowledge_alarm")}, blocking=True
    )
    assert state_of(hass, event_id).attributes["event_type"] == "acknowledged"
    assert state_of(hass, level_id).attributes["acknowledged"] is True
    tick(hass, freezer, 300)
    await hass.async_block_till_done()
    assert state_of(hass, event_id).attributes["event_type"] == "acknowledged"  # no repeat

    inject(hass, long_packet(position=0))
    await hass.async_block_till_done()
    assert state_of(hass, level_id).state == "closed"
    assert state_of(hass, event_id).attributes["event_type"] == "cleared"


async def test_sensors_only_entry_has_the_alarm_too(hass: HomeAssistant, entry_sensors_only: MockConfigEntry) -> None:
    await setup(hass, entry_sensors_only)
    for platform, key in (
        ("sensor", "open_level"),
        ("event", "open_alarm"),
        ("button", "acknowledge_alarm"),
        ("number", "warning_after"),
        ("switch", "ventilation_hint"),
    ):
        assert hass.states.get(entity_id(hass, platform, key)) is not None


async def test_settings_change_and_are_stored(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory
) -> None:
    await setup(hass, entry_with_key)
    warning_id, hint_id = entity_id(hass, "number", "warning_after"), entity_id(hass, "switch", "ventilation_hint")
    assert float(state_of(hass, warning_id).state) == 2
    assert state_of(hass, entity_id(hass, "number", "ventilation_max")).state == "15.0"

    await hass.services.async_call("number", "set_value", {"entity_id": warning_id, "value": 1}, blocking=True)
    await hass.services.async_call("switch", "turn_off", {"entity_id": hint_id}, blocking=True)
    assert float(state_of(hass, warning_id).state) == 1
    assert state_of(hass, hint_id).state == "off"

    inject(hass, long_packet(position=100))
    await hass.async_block_till_done()
    tick(hass, freezer, 60)
    await hass.async_block_till_done()
    assert state_of(hass, entity_id(hass, "sensor", "open_level")).state == "warning"

    tick(hass, freezer, 10)  # the delayed save
    await hass.async_block_till_done()
    stored = hass_storage[f"garage_door_ble.open_alarm.{entry_with_key.entry_id}"]["data"]
    assert stored["settings"]["warning_after"] == 60
    assert stored["settings"]["ventilation_hint"] is False
    assert stored["state"]["phase"] == "open"

    await hass.services.async_call("switch", "turn_on", {"entity_id": hint_id}, blocking=True)
    assert state_of(hass, hint_id).state == "on"


async def test_the_clock_survives_a_restart(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory
) -> None:
    """Until the drive is heard again the door may have been closed meanwhile:
    no level, no message. Then the stored clock counts."""
    opened = dt_util.utcnow().timestamp() - 400  # alarm already due, not sent
    hass_storage[f"garage_door_ble.open_alarm.{entry_with_key.entry_id}"] = {
        "version": STORAGE_VERSION,
        "key": f"garage_door_ble.open_alarm.{entry_with_key.entry_id}",
        "data": to_stored(AlarmSettings(), AlarmState(Phase.OPEN, opened, warned=True)),
    }
    await setup(hass, entry_with_key)
    level_id, event_id = entity_id(hass, "sensor", "open_level"), entity_id(hass, "event", "open_alarm")
    assert state_of(hass, level_id).state == "unknown"
    tick(hass, freezer, 600)
    await hass.async_block_till_done()
    assert state_of(hass, event_id).state == "unknown"  # nothing fired

    inject(hass, long_packet(position=100))
    await hass.async_block_till_done()
    assert state_of(hass, level_id).state == "alarm"
    assert state_of(hass, event_id).attributes["event_type"] == "alarm"


async def test_closed_while_home_assistant_was_down(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, hass_storage: dict[str, Any], freezer: FrozenDateTimeFactory
) -> None:
    opened = dt_util.utcnow().timestamp() - 400
    hass_storage[f"garage_door_ble.open_alarm.{entry_with_key.entry_id}"] = {
        "version": STORAGE_VERSION,
        "key": f"garage_door_ble.open_alarm.{entry_with_key.entry_id}",
        "data": to_stored(AlarmSettings(), AlarmState(Phase.OPEN, opened, warned=True)),
    }
    await setup(hass, entry_with_key)
    inject(hass, short_packet())  # status only, no position yet
    await hass.async_block_till_done()
    tick(hass, freezer, 60)
    await hass.async_block_till_done()
    event_id = entity_id(hass, "event", "open_alarm")
    assert state_of(hass, event_id).state == "unknown"

    inject(hass, long_packet(position=0))
    await hass.async_block_till_done()
    assert state_of(hass, entity_id(hass, "sensor", "open_level")).state == "closed"
    assert state_of(hass, event_id).attributes["event_type"] == "cleared"  # the warning before the restart


async def test_a_drive_out_of_reach_has_no_level(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    """E.g. Bluetooth switched off at the drive: the last position may be long
    outdated, so no level and no messages until it is heard again."""
    await setup(hass, entry_with_key)
    level_id, event_id = entity_id(hass, "sensor", "open_level"), entity_id(hass, "event", "open_alarm")
    inject(hass, long_packet(position=100))
    await hass.async_block_till_done()
    assert state_of(hass, level_id).state == "open"

    entry_with_key.runtime_data.coordinator._async_handle_unavailable(service_info(long_packet(position=100)))
    await hass.async_block_till_done()
    assert state_of(hass, level_id).state == "unknown"
    assert state_of(hass, level_id).attributes.get("since") is None
    tick(hass, freezer, 600)
    await hass.async_block_till_done()
    assert state_of(hass, event_id).state == "unknown"  # no warning, no alarm
    assert state_of(hass, entity_id(hass, "button", "acknowledge_alarm")).state != "unavailable"

    inject(hass, long_packet(position=99))  # Bluetooth reports only changed advertisements
    await hass.async_block_till_done()
    assert state_of(hass, level_id).state == "alarm"  # open all along, as far as we know
    assert state_of(hass, event_id).attributes["event_type"] == "alarm"


async def test_version_1_store_is_migrated_on_load(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, hass_storage: dict[str, Any]
) -> None:
    key = f"garage_door_ble.open_alarm.{entry_with_key.entry_id}"
    hass_storage[key] = {"version": 1, "key": key, "data": {"settings": {"repeat": 0}, "state": {}}}
    await setup(hass, entry_with_key)
    assert entry_with_key.runtime_data.open_alarm.settings.repeat is None
    assert float(state_of(hass, entity_id(hass, "number", "repeat")).state) == 0


async def test_zero_minutes_turn_repetition_off(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, freezer: FrozenDateTimeFactory
) -> None:
    await setup(hass, entry_with_key)
    repeat_id = entity_id(hass, "number", "repeat")
    assert float(state_of(hass, repeat_id).state) == 5

    await hass.services.async_call("number", "set_value", {"entity_id": repeat_id, "value": 0}, blocking=True)
    assert entry_with_key.runtime_data.open_alarm.settings.repeat is None
    assert float(state_of(hass, repeat_id).state) == 0

    await hass.services.async_call("number", "set_value", {"entity_id": repeat_id, "value": 3}, blocking=True)
    assert entry_with_key.runtime_data.open_alarm.settings.repeat == 180
    assert float(state_of(hass, repeat_id).state) == 3


async def test_removing_the_entry_removes_the_settings(
    hass: HomeAssistant, entry_with_key: MockConfigEntry, hass_storage: dict[str, Any]
) -> None:
    key = f"garage_door_ble.open_alarm.{entry_with_key.entry_id}"
    hass_storage[key] = {"version": STORAGE_VERSION, "key": key, "data": to_stored(AlarmSettings(), AlarmState())}
    await setup(hass, entry_with_key)
    await hass.config_entries.async_remove(entry_with_key.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


# -- blueprint -------------------------------------------------------------------------

type Blueprint = tuple[str, dict[str, list[ServiceCall]]]  # the door's alarm event, recorded service calls

BLUEPRINT = Path(__file__).parents[2] / "custom_components" / "garage_door_ble" / "blueprints" / "tor_offen.yaml"


@pytest.fixture
async def blueprint_automation(hass: HomeAssistant, entry_with_key: MockConfigEntry, tmp_path: Path) -> Blueprint:
    """The blueprint as an automation for the door, a phone and a Telegram chat;
    the services it calls are recorded."""
    target = tmp_path / "blueprints" / "automation" / "garage_door_ble"
    target.mkdir(parents=True)
    shutil.copy(BLUEPRINT, target)
    hass.config.config_dir = str(tmp_path)

    phone_entry = MockConfigEntry(domain="mobile_app")
    phone_entry.add_to_hass(hass)
    phone = dr.async_get(hass).async_get_or_create(
        config_entry_id=phone_entry.entry_id, identifiers={("mobile_app", "pixel")}, name="Pixel"
    )
    await setup(hass, entry_with_key)
    calls = {
        "notify": async_mock_service(hass, "notify", "mobile_app_pixel"),
        "telegram": async_mock_service(hass, "telegram_bot", "send_message"),
        "answer": async_mock_service(hass, "telegram_bot", "answer_callback_query"),
        "close": async_mock_service(hass, "cover", "close_cover"),
    }
    door = entity_id(hass, "event", "open_alarm")
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "id": "tor_offen",
                "use_blueprint": {
                    "path": "garage_door_ble/tor_offen.yaml",
                    "input": {"doors": [door], "mobile_devices": [phone.id], "telegram_chat": "4711"},
                },
            }
        },
    )
    await hass.async_block_till_done()
    assert hass.states.async_entity_ids("automation")
    return door, calls


async def test_blueprint_sends_alarm_with_buttons(
    hass: HomeAssistant, blueprint_automation: Blueprint, freezer: FrozenDateTimeFactory
) -> None:
    door, calls = blueprint_automation
    inject(hass, long_packet(position=100))
    await hass.async_block_till_done()
    tick(hass, freezer, 300)
    await hass.async_block_till_done()

    app = calls["notify"][-1].data
    assert "Garage" in app["message"] and "5 Minuten" in app["message"]
    assert app["data"]["tag"] == f"garage_door_{door.replace('.', '_')}"
    assert app["data"]["actions"] == [
        {"title": "Quittieren", "action": f"GARAGE_DOOR_ACK {door}"},
        {"title": "Schließen", "action": f"GARAGE_DOOR_CLOSE {door}"},
    ]
    telegram = calls["telegram"][-1].data
    assert telegram["target"] == 4711  # rendered as a number, as Telegram wants
    assert telegram["inline_keyboard"] == [f"Quittieren:/GARAGE_DOOR_ACK {door}, Schließen:/GARAGE_DOOR_CLOSE {door}"]


async def test_blueprint_clears_an_alarm_right_after_it(hass: HomeAssistant, blueprint_automation: Blueprint) -> None:
    """Runs are parallel, but each starts eagerly and sends before the next event: the clearing comes last."""
    door, calls = blueprint_automation
    now = dt_util.utcnow()
    hass.states.async_set(door, now.isoformat(), {"event_type": "alarm", "since": now.isoformat()})
    hass.states.async_set(door, (now + timedelta(seconds=1)).isoformat(), {"event_type": "cleared"})
    await hass.async_block_till_done()
    messages = [call.data["message"] for call in calls["notify"]]
    assert len(messages) == 2
    assert messages[-1] == "clear_notification"


async def test_blueprint_acknowledge_from_the_app_and_clear(
    hass: HomeAssistant, blueprint_automation: Blueprint, freezer: FrozenDateTimeFactory
) -> None:
    door, calls = blueprint_automation
    inject(hass, long_packet(position=100))
    await hass.async_block_till_done()
    tick(hass, freezer, 300)
    await hass.async_block_till_done()

    hass.bus.async_fire("mobile_app_notification_action", {"action": f"GARAGE_DOOR_ACK {door}"})
    await hass.async_block_till_done()
    assert state_of(hass, door).attributes["event_type"] == "acknowledged"
    assert calls["notify"][-1].data["message"] == "clear_notification"

    count = len(calls["notify"])
    tick(hass, freezer, 300)
    await hass.async_block_till_done()
    assert len(calls["notify"]) == count  # no repeat after acknowledging


async def test_blueprint_close_from_telegram(
    hass: HomeAssistant, blueprint_automation: Blueprint, freezer: FrozenDateTimeFactory
) -> None:
    door, calls = blueprint_automation
    inject(hass, long_packet(position=100))
    await hass.async_block_till_done()
    tick(hass, freezer, 120)
    await hass.async_block_till_done()
    assert calls["notify"][-1].data["message"] == "Garage ist offen."

    hass.bus.async_fire("telegram_callback", {"id": "q1", "chat_id": 4711, "data": f"/GARAGE_DOOR_CLOSE {door}"})
    for _ in range(20):  # not till done: the run waits up to 60 s for the door
        await asyncio.sleep(0)
    assert calls["answer"][-1].data["callback_query_id"] == "q1"
    assert calls["close"][-1].data["entity_id"] == [entity_id(hass, "cover", "door")]
    tick(hass, freezer, 61)  # the mock does not move the door
    await hass.async_block_till_done()
    assert calls["telegram"][-1].data["message"] == "❌ Garage ist nach 60 s nicht zu."


async def test_blueprint_ignores_foreign_buttons(hass: HomeAssistant, blueprint_automation: Blueprint) -> None:
    _, calls = blueprint_automation
    hass.bus.async_fire("mobile_app_notification_action", {"action": "GARAGE_DOOR_CLOSE cover.someone_elses"})
    hass.bus.async_fire("telegram_callback", {"id": "q2", "chat_id": 4711, "data": "/whatever"})
    await hass.async_block_till_done()
    assert calls["close"] == [] and calls["answer"] == []


async def test_blueprint_ignores_buttons_from_other_chats(hass: HomeAssistant, blueprint_automation: Blueprint) -> None:
    """The bot may be allowed in more chats than the one the alarm goes to."""
    door, calls = blueprint_automation
    hass.bus.async_fire("telegram_callback", {"id": "q3", "chat_id": 999, "data": f"/GARAGE_DOOR_CLOSE {door}"})
    hass.bus.async_fire("telegram_callback", {"id": "q4", "data": f"/GARAGE_DOOR_ACK {door}"})
    await hass.async_block_till_done()
    assert calls["close"] == [] and calls["answer"] == []


async def test_blueprint_close_from_the_app_succeeds(
    hass: HomeAssistant, blueprint_automation: Blueprint, freezer: FrozenDateTimeFactory
) -> None:
    door, calls = blueprint_automation
    inject(hass, long_packet(position=100))
    await hass.async_block_till_done()
    tick(hass, freezer, 120)
    await hass.async_block_till_done()

    hass.bus.async_fire("mobile_app_notification_action", {"action": f"GARAGE_DOOR_CLOSE {door}"})
    for _ in range(20):
        await asyncio.sleep(0)
    assert calls["close"]
    inject(hass, long_packet(position=0))  # the door arrives ...
    for _ in range(20):
        await asyncio.sleep(0)
    tick(hass, freezer, 11)  # ... and counts as resting after the settle time
    await hass.async_block_till_done()
    assert calls["telegram"][-1].data["message"] == "✅ Garage ist zu."
    assert state_of(hass, door).attributes["event_type"] == "cleared"
