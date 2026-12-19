"""What Home Assistant gets from the integration, as a whole: entities, device and diagnostics.

A change shows up in the snapshot diff of the pull request. Update on purpose with `pytest --snapshot-update`.
"""

from __future__ import annotations

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator
from syrupy.assertion import SnapshotAssertion

from .conftest import inject, long_packet, short_packet


@pytest.fixture(autouse=True)
def fixed_time(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2026-01-01T12:00:00+00:00")


async def _setup_with_position(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    inject(hass, short_packet())
    inject(hass, long_packet(position=40))
    # The first read of the operating data runs as a background task.
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize("entry_fixture", ["entry_with_key", "entry_sensors_only"])
async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
    snapshot: SnapshotAssertion,
    entry_fixture: str,
    request: pytest.FixtureRequest,
) -> None:
    entry: MockConfigEntry = request.getfixturevalue(entry_fixture)
    await _setup_with_position(hass, entry)
    entities = sorted(er.async_entries_for_config_entry(entity_registry, entry.entry_id), key=lambda e: e.entity_id)
    assert entities
    for entity in entities:
        assert entity == snapshot(name=f"{entity.entity_id}-entry")
        assert hass.states.get(entity.entity_id) == snapshot(name=f"{entity.entity_id}-state")
    assert dr.async_entries_for_config_entry(device_registry, entry.entry_id) == snapshot(name="devices")


async def test_diagnostics(
    hass: HomeAssistant,
    entry_with_key: MockConfigEntry,
    hass_client: ClientSessionGenerator,
    snapshot: SnapshotAssertion,
) -> None:
    await _setup_with_position(hass, entry_with_key)
    assert await get_diagnostics_for_config_entry(hass, hass_client, entry_with_key) == snapshot
