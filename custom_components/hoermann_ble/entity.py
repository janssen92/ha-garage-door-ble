"""Base entities for Hoermann BLE."""

from __future__ import annotations

from homeassistant.components.bluetooth.passive_update_coordinator import PassiveBluetoothCoordinatorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.entity import Entity, EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_PRODUCT_NAME, CONF_SERIAL_NO, DOMAIN
from .coordinator import HoermannCoordinator
from .open_alarm import OpenAlarm
from .operating_data import OperatingDataCoordinator


def device_info(address: str, entry: ConfigEntry) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, address)},
        connections={(CONNECTION_BLUETOOTH, address)},
        manufacturer="Hörmann",
        model=entry.data.get(CONF_PRODUCT_NAME),
        serial_number=entry.data.get(CONF_SERIAL_NO),
        name=entry.title,
    )


class HoermannEntity(PassiveBluetoothCoordinatorEntity[HoermannCoordinator]):
    """An entity of one drive; state comes from the advertisement coordinator."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: HoermannCoordinator, description: EntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.address}_{description.key}"
        self._attr_device_info = device_info(coordinator.address, coordinator.entry)


class HoermannOperatingEntity(CoordinatorEntity[OperatingDataCoordinator]):
    """An entity of one drive; state read from the drive itself (needs the key)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: OperatingDataCoordinator, address: str, description: EntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{address}_{description.key}"
        self._attr_device_info = device_info(address, coordinator.entry)


class HoermannAlarmEntity(Entity):
    """An entity of the open-door alarm: available as long as the entry is
    loaded - an alarm must not vanish because the drive is out of reach."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, alarm: OpenAlarm, address: str, entry: ConfigEntry, description: EntityDescription) -> None:
        self.entity_description = description
        self._alarm = alarm
        self._address = address
        self._attr_unique_id = f"{address}_{description.key}"
        self._attr_device_info = device_info(address, entry)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self._alarm.async_add_listener(self.async_write_ha_state))
