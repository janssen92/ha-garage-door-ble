"""
Abstract transport interface. DriveClient (client.py) only knows this
interface, not bleak/BlueZ directly - a port to a different BLE stack (e.g.
NimBLE/Zephyr on a microcontroller) only needs to reimplement these few
methods; the whole protocol flow in client.py stays the same.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable


class BleTransport(ABC):
    """A connected GATT channel to exactly one Hoermann BlueSecur drive."""

    @abstractmethod
    async def connect(self) -> None:
        """Raises DriveUnreachable if no connection can be established."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Closes the connection; no-op if there is none."""

    @abstractmethod
    async def write(self, data: bytes) -> None:
        """Writes <= GATT_WRITE_CHUNK_SIZE bytes to the TX characteristic
        (Write Without Response - see the protocol.py module docstring)."""

    @abstractmethod
    async def start_notify(self, callback: Callable[[bytes], None]) -> None:
        """Subscribes to notifications on the RX characteristic."""

    @abstractmethod
    async def stop_notify(self) -> None:
        """Ends the subscription of start_notify."""

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Whether the GATT connection is up."""

    @property
    def disconnect_reason(self) -> int | None:
        """HCI reason code of the last disconnect, None if unknown."""
        return None

    async def __aenter__(self) -> BleTransport:
        await self.connect()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.disconnect()
