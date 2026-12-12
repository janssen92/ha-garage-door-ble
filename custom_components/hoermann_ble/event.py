"""Event entity "open-door alarm": what notifications hang on (blueprint).

Every event names the entities a notification needs for its buttons, so the
blueprint does not have to guess entity ids (they depend on the language).
"""

from __future__ import annotations

from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import HoermannConfigEntry
from .const import DOMAIN
from .entity import HoermannAlarmEntity
from .open_alarm import AlarmEvent

OPEN_ALARM = EventEntityDescription(
    key="open_alarm", translation_key="open_alarm", event_types=[event.value for event in AlarmEvent]
)


async def async_setup_entry(
    hass: HomeAssistant, entry: HoermannConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    data = entry.runtime_data
    async_add_entities([OpenAlarmEvent(data.open_alarm, data.coordinator.address, entry, OPEN_ALARM)])


class OpenAlarmEvent(HoermannAlarmEntity, EventEntity):
    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._alarm.async_add_event_listener(self._async_on_event))

    @callback
    def _async_on_event(self, event: AlarmEvent) -> None:
        registry = er.async_get(self.hass)
        self._trigger_event(
            event.value,
            {
                "level": self._alarm.level,
                "since": self._alarm.since,
                "acknowledge_entity": registry.async_get_entity_id(
                    "button", DOMAIN, f"{self._address}_acknowledge_alarm"
                ),
                # None without a key: no "close" button then
                "cover_entity": registry.async_get_entity_id("cover", DOMAIN, f"{self._address}_door"),
            },
        )
        self.async_write_ha_state()
