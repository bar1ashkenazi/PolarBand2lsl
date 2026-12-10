"""The computer's own Bluetooth, through the bleak library (Windows/macOS/Linux)."""
from __future__ import annotations

import asyncio
import logging
from typing import Callable

from .base import Backend, Connection, FoundDevice

log = logging.getLogger(__name__)


class BleakConnection(Connection):
    def __init__(self, client) -> None:
        super().__init__()
        self.client = client

    async def read(self, uuid: str) -> bytes:
        return bytes(await self.client.read_gatt_char(uuid))

    async def write(self, uuid: str, data: bytes) -> None:
        await self.client.write_gatt_char(uuid, data, response=True)

    async def subscribe(self, uuid: str, callback: Callable[[bytes], None]) -> None:
        await self.client.start_notify(uuid, lambda _sender, data: callback(bytes(data)))

    async def close(self) -> None:
        try:
            await asyncio.wait_for(self.client.disconnect(), 5)
        except Exception as e:  # never let a stuck disconnect block us
            log.debug("disconnect: %r", e)


class SystemBackend(Backend):
    async def scan(self, timeout: float) -> list[FoundDevice]:
        from bleak import BleakScanner

        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
        out = []
        for device, adv in found.values():
            name = adv.local_name or device.name or ""
            out.append(FoundDevice(name, device.address, adv.rssi))
        return out

    async def connect(self, address: str, timeout: float) -> Connection:
        from bleak import BleakClient

        loop = asyncio.get_running_loop()
        conn: BleakConnection | None = None

        def on_disconnect(_client):
            if conn is not None:
                loop.call_soon_threadsafe(conn.disconnected.set)

        client = BleakClient(address, disconnected_callback=on_disconnect, timeout=timeout)
        conn = BleakConnection(client)
        try:
            await asyncio.wait_for(client.connect(), timeout + 5)
        except BaseException:
            await conn.close()
            raise
        return conn
