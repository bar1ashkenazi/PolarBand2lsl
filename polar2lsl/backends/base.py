"""Common interface for the two ways of reaching the strap."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable


@dataclass
class FoundDevice:
    name: str
    address: str
    rssi: int | None = None

    def label(self) -> str:
        rssi = f", signal {self.rssi} dBm" if self.rssi is not None else ""
        return f"{self.name} ({self.address}{rssi})"


class Connection:
    """An open connection to one strap."""

    def __init__(self) -> None:
        # Set by the backend the moment the link drops.
        self.disconnected = asyncio.Event()

    async def read(self, uuid: str) -> bytes:
        raise NotImplementedError

    async def write(self, uuid: str, data: bytes) -> None:
        raise NotImplementedError

    async def subscribe(self, uuid: str, callback: Callable[[bytes], None]) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        raise NotImplementedError


class Backend:
    """A Bluetooth adapter: either the system one or a USB dongle."""

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def scan(self, timeout: float) -> list[FoundDevice]:
        raise NotImplementedError

    async def connect(self, address: str, timeout: float) -> Connection:
        raise NotImplementedError


class AdapterError(Exception):
    """A problem with the adapter itself, with a message meant for the user."""


class NoDongleError(AdapterError):
    """No usable dongle is plugged in right now. Worth retrying: one may appear."""


class UnsupportedDongleError(AdapterError):
    """This dongle's chip cannot be used by the app. Retrying will not help."""
