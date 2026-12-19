"""Control plane against the simulated drive - no real Bluetooth."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from unittest.mock import MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from sim_drive import SimDrive

from custom_components.garage_door_ble.controller import DriveController, Sent, _async_connected, _link
from custom_components.garage_door_ble.drive_lib import (
    DriveClient,
    DriveDisconnected,
    DriveUnreachable,
    NoAcknowledgement,
)

from .conftest import ADDRESS


@pytest.fixture
def drive() -> SimDrive:
    return SimDrive()


@pytest.fixture
def controller(hass: HomeAssistant, drive: SimDrive) -> DriveController:
    return DriveController(hass, drive.paired(ADDRESS), "Garage")


async def test_sends_the_channel_and_disconnects(
    hass: HomeAssistant, controller: DriveController, drive: SimDrive
) -> None:
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(),
        ),
        patch(
            "custom_components.garage_door_ble.controller.establish_connection",
            side_effect=lambda *a, **k: drive.bleak_client(),
        ) as connect,
    ):
        await controller.async_send_channel(4)
        await controller.async_send_channel(5)
    assert connect.await_count == 2
    assert drive.received_channels == [4, 5]
    assert drive.rejected == []
    assert not drive.is_connected


async def test_nothing_is_sent_if_no_longer_wanted(
    hass: HomeAssistant, controller: DriveController, drive: SimDrive
) -> None:
    """Asked after connecting, right before the command would go out."""
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(),
        ),
        patch("custom_components.garage_door_ble.controller.establish_connection", return_value=drive.bleak_client()),
    ):
        assert await controller.async_send_channel(1, lambda: False) is Sent.WITHDRAWN
    assert drive.received_channels == []
    assert not drive.is_connected


async def test_a_dropped_command_is_unacknowledged(
    hass: HomeAssistant, controller: DriveController, drive: SimDrive
) -> None:
    """Seen live: the drive closes the link right after the command, without its
    gate state, and the door stands. Not an error - the caller decides."""
    drive.swallow_commands = 1
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(),
        ),
        patch(
            "custom_components.garage_door_ble.controller.establish_connection",
            side_effect=lambda *a, **k: drive.bleak_client(),
        ),
    ):
        assert await controller.async_send_channel(4) is Sent.UNACKNOWLEDGED
        assert controller.command_latency is None  # only acknowledged commands count
        assert await controller.async_send_channel(4) is Sent.ACKNOWLEDGED
    assert drive.received_channels == [4]
    latency = controller.command_latency
    assert latency is not None and 0 <= latency < 5


async def test_no_connectable_path(hass: HomeAssistant, controller: DriveController) -> None:
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address", return_value=None
        ),
        pytest.raises(HomeAssistantError) as err,
    ):
        await controller.async_send_channel(1)
    assert err.value.translation_key == "no_connectable_path"


async def test_connection_failure(hass: HomeAssistant, controller: DriveController) -> None:
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(),
        ),
        patch(
            "custom_components.garage_door_ble.controller.establish_connection", side_effect=BleakError("out of range")
        ),
        pytest.raises(HomeAssistantError) as err,
    ):
        await controller.async_send_channel(1)
    assert err.value.translation_key == "command_failed"
    assert (err.value.translation_placeholders or {})["error"] == "out of range"


async def test_drive_disconnects_mid_command(hass: HomeAssistant, controller: DriveController, drive: SimDrive) -> None:
    drive.drop_after_chunks = 1
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(),
        ),
        patch("custom_components.garage_door_ble.controller.establish_connection", return_value=drive.bleak_client()),
        pytest.raises(HomeAssistantError) as err,
    ):
        await controller.async_send_channel(1)
    assert err.value.translation_key == "command_failed"
    assert isinstance(err.value.__cause__, DriveDisconnected)
    assert drive.received_channels == []


async def test_reads_properties(hass: HomeAssistant, controller: DriveController, drive: SimDrive) -> None:
    drive.properties = {17: 2, 18: 1}
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(),
        ),
        patch("custom_components.garage_door_ble.controller.establish_connection", return_value=drive.bleak_client()),
    ):
        assert await controller.async_read_properties([17]) == {17: 2}
    assert drive.rejected == []


async def _talk(
    hass: HomeAssistant, drive: SimDrive, exchange: Callable[[DriveClient], Awaitable[None]], within: float = 5.0
) -> None:
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(),
        ),
        patch("custom_components.garage_door_ble.controller.establish_connection", return_value=drive.bleak_client()),
    ):
        return await _async_connected(hass, ADDRESS, "Garage", exchange, within=within)


async def test_bluetooth_error_while_talking_is_a_lost_link(hass: HomeAssistant, drive: SimDrive) -> None:
    async def exchange(_client: DriveClient) -> None:
        raise BleakError("gone")

    with pytest.raises(DriveDisconnected) as err:
        await _talk(hass, drive, exchange)
    assert err.value.outcome_unknown
    assert not drive.is_connected


async def test_time_running_out_after_sending_leaves_the_outcome_open(hass: HomeAssistant, drive: SimDrive) -> None:
    """The command may be out: a second press must not count on 'nothing happened'."""

    async def exchange(_client: DriveClient) -> None:
        await asyncio.Event().wait()

    with pytest.raises(NoAcknowledgement) as err:
        await _talk(hass, drive, exchange, within=0.05)
    assert err.value.outcome_unknown
    assert not drive.is_connected


async def test_problems_before_sending_mean_nothing_was_sent(hass: HomeAssistant, drive: SimDrive) -> None:
    async def never(_client: DriveClient) -> None:
        raise AssertionError("must not run")

    async def hang(*_args: object, **_kwargs: object) -> None:
        await asyncio.Event().wait()

    with (
        patch.object(DriveClient, "wait_for_any_notification", side_effect=BleakError("gone")),
        pytest.raises(DriveUnreachable),
    ):
        await _talk(hass, drive, never)
    with patch.object(DriveClient, "wait_for_any_notification", hang), pytest.raises(DriveUnreachable):
        await _talk(hass, drive, never, within=0.05)


async def test_one_connection_per_drive(hass: HomeAssistant, controller: DriveController, drive: SimDrive) -> None:
    """Pairing (or anything else on the drive) holds the lock: a command waits."""
    with (
        patch(
            "custom_components.garage_door_ble.controller.bluetooth.async_ble_device_from_address",
            return_value=MagicMock(),
        ),
        patch(
            "custom_components.garage_door_ble.controller.establish_connection", return_value=drive.bleak_client()
        ) as connect,
    ):
        async with _link(hass, ADDRESS).lock:
            task = asyncio.create_task(controller.async_send_channel(4))
            for _ in range(5):
                await asyncio.sleep(0)
            assert connect.await_count == 0
        assert await task is Sent.ACKNOWLEDGED
    assert drive.received_channels == [4]
