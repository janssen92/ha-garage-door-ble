"""icons.json names only entities and states that exist (hassfest checks the format, not this)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

PACKAGE = Path(__file__).parents[2] / "custom_components" / "garage_door_ble"


def _load(name: str) -> dict[str, Any]:
    entities: dict[str, Any] = json.loads((PACKAGE / name).read_text())["entity"]
    return entities


def _states(entry: dict[str, Any]) -> set[str]:
    return set(entry.get("state", {}))


def test_every_icon_belongs_to_a_translated_entity_and_state() -> None:
    icons, strings = _load("icons.json"), _load("strings.json")
    for platform, entities in icons.items():
        for key, icon in entities.items():
            assert key in strings.get(platform, {}), f"{platform}.{key} has no translation key"
            if platform == "sensor":
                assert _states(icon) <= _states(strings[platform][key]), f"{platform}.{key}: unknown state"
            for attribute, spec in icon.get("state_attributes", {}).items():
                known = _states(strings[platform][key]["state_attributes"][attribute])
                assert _states(spec) <= known, f"{platform}.{key}.{attribute}: unknown state"


def test_every_alarm_level_and_event_has_its_own_icon() -> None:
    icons, strings = _load("icons.json"), _load("strings.json")
    assert _states(icons["sensor"]["open_level"]) == _states(strings["sensor"]["open_level"])
    event_types = icons["event"]["open_alarm"]["state_attributes"]["event_type"]
    assert _states(event_types) == _states(strings["event"]["open_alarm"]["state_attributes"]["event_type"])
