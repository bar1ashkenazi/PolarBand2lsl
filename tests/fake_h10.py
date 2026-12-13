"""
A simulated Polar H10 on a simulated Bluetooth link (Bumble LocalLink), so the
whole program - dongle backend, reconnect logic, LSL output - can be tested
without hardware.
"""
from __future__ import annotations

import asyncio
import math

from bumble.att import Attribute
from bumble.controller import Controller
from bumble.core import AdvertisingData
from bumble.device import Device
from bumble.gatt import Characteristic, CharacteristicValue, Service
from bumble.hci import Address
from bumble.host import Host
from bumble.link import LocalLink
from bumble.transport.common import AsyncPipeSink

from polar2lsl import protocol as P
from polar2lsl.backends import NoDongleError
from polar2lsl.backends.usb_dongle import UsbDongleBackend

H10_ADDRESS = "C9:09:F1:4C:AA:4D"
H10_NAME = "Polar H10 ABCD1234"
SAMPLES_PER_FRAME = 73


class FakeH10:
    def __init__(self, link: LocalLink) -> None:
        controller = Controller("H10", link=link)
        self.device = Device(name=H10_NAME, address=Address(H10_ADDRESS),
                             host=Host(controller, AsyncPipeSink(controller)))
        self.connection = None
        self.streaming = False
        self.silent = False
        self.sensor_ns = 600_000_000_000_000_000
        self.n = 0
        self._sender: asyncio.Task | None = None

        RW = Attribute.READABLE | Attribute.WRITEABLE
        self.ctrl = Characteristic(
            P.PMD_CONTROL,
            Characteristic.Properties.READ | Characteristic.Properties.WRITE
            | Characteristic.Properties.INDICATE,
            RW, CharacteristicValue(read=lambda c: b"\x0f\x05", write=self._on_control))
        self.data = Characteristic(P.PMD_DATA, Characteristic.Properties.NOTIFY,
                                   Attribute.READABLE, b"")
        self.hr = Characteristic(P.HEART_RATE_MEASUREMENT, Characteristic.Properties.NOTIFY,
                                 Attribute.READABLE, b"")
        battery = Characteristic(P.BATTERY_LEVEL, Characteristic.Properties.READ,
                                 Attribute.READABLE, bytes([87]))
        self.device.add_services([
            Service(P.PMD_SERVICE, [self.ctrl, self.data]),
            Service("180D", [self.hr]),
            Service("180F", [battery]),
        ])
        self.device.on("connection", self._on_connection)

    async def start(self) -> None:
        await self.device.power_on()
        adv = bytes(AdvertisingData([
            (AdvertisingData.FLAGS, bytes([0x06])),
            (AdvertisingData.COMPLETE_LOCAL_NAME, H10_NAME.encode()),
        ]))
        await self.device.start_advertising(auto_restart=True, advertising_data=adv)

    def _on_connection(self, connection) -> None:
        self.connection = connection
        connection.on("disconnection", lambda *_: self._on_disconnection())

    def _on_disconnection(self) -> None:
        self.streaming = False
        self.connection = None

    def _on_control(self, connection, value: bytes) -> None:
        op, meas = value[0], value[1]
        if op == P.OP_START and meas == P.MEASUREMENT_ECG:
            err = P.PMD_ALREADY_IN_STATE if self.streaming else 0
            self.streaming = True
            if self._sender is None or self._sender.done():
                self._sender = asyncio.ensure_future(self._send_loop())
        elif op == P.OP_STOP:
            err = 0
            self.streaming = False
        else:
            err = 1
        asyncio.ensure_future(self.device.indicate_subscribers(
            self.ctrl, bytes([0xF0, op, meas, err, 0x00])))

    async def _send_loop(self) -> None:
        period = SAMPLES_PER_FRAME / P.ECG_SAMPLING_FREQ
        while self.streaming and self.connection is not None:
            await asyncio.sleep(period)
            if self.silent or not self.streaming or self.connection is None:
                continue
            samples = []
            for _ in range(SAMPLES_PER_FRAME):
                self.n += 1
                samples.append(int(1000 * math.sin(2 * math.pi * self.n / P.ECG_SAMPLING_FREQ)))
            self.sensor_ns += int(SAMPLES_PER_FRAME * 1e9 / P.ECG_SAMPLING_FREQ)
            frame = (bytes([0x00]) + self.sensor_ns.to_bytes(8, "little") + bytes([0x00])
                     + b"".join(s.to_bytes(3, "little", signed=True) for s in samples))
            try:
                await self.device.notify_subscribers(self.data, frame)
                await self.device.notify_subscribers(self.hr, bytes([0x00, 72]))
            except Exception:
                pass

    async def drop_link(self) -> None:
        if self.connection is not None:
            await self.connection.disconnect()


class SimWorld:
    """Lives inside the streamer's event loop. Creates one fake strap, and a
    fresh fake 'dongle' controller every time the backend is opened."""

    def __init__(self) -> None:
        self.link: LocalLink | None = None
        self.h10: FakeH10 | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.opens = 0
        self.unplugged = False

    async def _ensure(self) -> None:
        if self.link is None:
            self.loop = asyncio.get_running_loop()
            self.link = LocalLink()
            self.h10 = FakeH10(self.link)
            await self.h10.start()

    async def hci_factory(self):
        await self._ensure()
        if self.unplugged:
            raise NoDongleError("The dongle is not plugged in.")
        self.opens += 1
        controller = Controller(f"Dongle{self.opens}", link=self.link)

        async def close():
            try:
                self.link.remove_controller(controller)
            except KeyError:
                pass

        return controller, AsyncPipeSink(controller), close

    def backend(self, adapter_id: str = "usb:0000:0000") -> UsbDongleBackend:
        return UsbDongleBackend(adapter_id[4:], hci_factory=self.hci_factory)

    # thread-safe controls for the test
    def drop_link(self) -> None:
        asyncio.run_coroutine_threadsafe(self.h10.drop_link(), self.loop).result(5)

    def unplug(self) -> None:
        """Pull the dongle out: the link dies and the dongle cannot be opened."""
        self.unplugged = True
        self.drop_link()

    def plug_in(self) -> None:
        self.unplugged = False

    def set_silent(self, silent: bool) -> None:
        self.loop.call_soon_threadsafe(setattr, self.h10, "silent", silent)
