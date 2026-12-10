"""
A USB Bluetooth dongle driven directly (bypassing the operating system's
Bluetooth) through Google's Bumble library.

Works with any dongle that speaks standard Bluetooth HCI over USB (most do:
CSR, Realtek, Broadcom, Intel, Nordic with HCI firmware, ...).
On Windows the dongle first needs the WinUSB driver (one-time, with Zadig);
see README.md.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import platform
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from .base import AdapterError, Backend, Connection, FoundDevice

log = logging.getLogger(__name__)

USB_BT_HCI_CLASS = (0xE0, 0x01, 0x01)

KNOWN_VENDORS = {
    0x0A12: "CSR / Qualcomm",
    0x0BDA: "Realtek",
    0x8087: "Intel",
    0x0A5C: "Broadcom",
    0x04B4: "Cypress",
    0x1915: "Nordic Semiconductor",
    0x2FE3: "Nordic (Zephyr)",
    0x2357: "TP-Link",
    0x0B05: "ASUS",
    0x050D: "Belkin",
    0x13D3: "IMC / AzureWave",
    0x0489: "Foxconn",
    0x0CF3: "Qualcomm Atheros",
    0x04CA: "Lite-On",
    0x10D7: "Actions Semi",
    0x2C4E: "Mercusys",
}

# Dongles that look like USB serial devices and do not speak HCI.
NON_HCI_DONGLES = {
    (0x2458, 0x0001): "Silicon Labs BLED112 (BGAPI) - not an HCI dongle, not supported yet",
}

KEYS_FILE = Path.home() / "Polar2LSL" / "bluetooth_keys.json"


@dataclass
class UsbAdapter:
    spec: str          # e.g. "0a12:0001" or "0a12:0001#1"
    label: str
    ready: bool
    note: str = ""


def _libusb():
    import usb1
    from bumble.transport.usb import load_libusb
    load_libusb()
    return usb1


def _is_bt_hci(device) -> bool:
    if (device.getDeviceClass(), device.getDeviceSubClass(),
            device.getDeviceProtocol()) == USB_BT_HCI_CLASS:
        return True
    if device.getDeviceClass() in (0x00, 0xEF):
        try:
            for configuration in device:
                for interface in configuration:
                    for setting in interface:
                        if (setting.getClass(), setting.getSubClass(),
                                setting.getProtocol()) == USB_BT_HCI_CLASS:
                            return True
        except Exception:
            pass
    return False


def list_usb_adapters() -> list[UsbAdapter]:
    """Find Bluetooth dongles on USB and check whether we can open them."""
    try:
        usb1 = _libusb()
    except Exception as e:
        log.warning("USB support unavailable: %r", e)
        return []

    result: list[UsbAdapter] = []
    seen: dict[tuple[int, int], int] = {}
    with usb1.USBContext() as ctx:
        for dev in ctx.getDeviceIterator(skip_on_error=True):
            vid, pid = dev.getVendorID(), dev.getProductID()
            if (vid, pid) in NON_HCI_DONGLES:
                result.append(UsbAdapter(f"{vid:04x}:{pid:04x}", f"USB dongle {vid:04x}:{pid:04x}",
                                         False, NON_HCI_DONGLES[(vid, pid)]))
                continue
            if not _is_bt_hci(dev):
                continue
            index = seen.get((vid, pid), 0)
            seen[(vid, pid)] = index + 1
            spec = f"{vid:04x}:{pid:04x}" + (f"#{index}" if index else "")

            product = None
            ready, note = True, ""
            try:
                handle = dev.open()
                try:
                    product = handle.getProduct()
                except Exception:
                    pass
                handle.close()
            except usb1.USBError as e:
                ready = False
                note = _explain_usb_error(e)

            vendor = KNOWN_VENDORS.get(vid, "Unknown vendor")
            name = product or vendor
            result.append(UsbAdapter(spec, f"USB dongle: {name} [{vid:04x}:{pid:04x}]", ready, note))
    return result


def _explain_usb_error(e: Exception) -> str:
    text = str(e).upper()
    if platform.system() == "Windows" and ("NOT_SUPPORTED" in text or "ACCESS" in text
                                           or "NOT_FOUND" in text):
        return ("Cannot open the dongle. Either another program has it open (close other "
                "copies of this app - only one program can use the dongle at a time), or "
                "Windows is still using it: then do the one-time dongle setup (Zadig) - "
                "only for the dongle, not the computer's built-in Bluetooth.")
    if "BUSY" in text:
        return "The dongle is in use by another program (maybe another copy of this app)."
    if "ACCESS" in text:
        return "No permission to open the dongle (on Linux: add a udev rule or run with sudo)."
    if "NO_DEVICE" in text:
        return "The dongle was unplugged."
    return f"Cannot open the dongle: {e}"


def _bundled_firmware_dir() -> Path | None:
    roots = [Path(sys._MEIPASS)] if getattr(sys, "_MEIPASS", None) else []
    roots.append(Path(__file__).resolve().parents[2] / "vendor")
    for root in roots:
        d = root / "rtk_firmware"
        if d.is_dir():
            return d
    return None


def _use_bundled_firmware() -> None:
    """Let Bumble find the Realtek firmware shipped with the app."""
    d = _bundled_firmware_dir()
    if d and "BUMBLE_RTK_FIRMWARE_DIR" not in os.environ:
        os.environ["BUMBLE_RTK_FIRMWARE_DIR"] = str(d)


def _transport_name(spec: str) -> str:
    """Bumble only loads Realtek firmware for USB IDs it knows. Many brands
    (Mercusys, TP-Link, ...) sell Realtek chips under their own IDs, so ask for
    the Realtek driver for every non-Intel dongle; it checks the chip's version
    first and does nothing for chips that are not Realtek."""
    vid = int(spec.split(":")[0], 16)
    if vid == 0x8087:
        return f"usb:{spec}"
    return f"usb:[driver=rtk]{spec}"


def _peer_address(address: str, Address):
    """Build the strap's address with the right type.

    Scans give "AA:BB:../P" (public) or ".../R"; an address typed by hand or saved
    by an older version has no suffix, and Bumble would then assume "random" -
    the dongle then waits for a device that never answers. Without a suffix:
    a random static address has the two top bits set; anything else is treated
    as public (Polar H10 straps use public addresses)."""
    a = address.strip().upper()
    if a.endswith("/P") or a.endswith("/R"):
        return Address(a[:-2], Address.PUBLIC_DEVICE_ADDRESS if a.endswith("/P")
                       else Address.RANDOM_DEVICE_ADDRESS)
    first = int(a.split(":")[0], 16)
    kind = (Address.RANDOM_DEVICE_ADDRESS if first & 0xC0 == 0xC0
            else Address.PUBLIC_DEVICE_ADDRESS)
    return Address(a, kind)


def _own_address(spec: str):
    """A fixed random-static address per dongle, so any bond with the strap stays valid."""
    from bumble.hci import Address
    b = bytearray(hashlib.sha256(spec.encode()).digest()[:6])
    b[0] |= 0xC0
    return Address(":".join(f"{x:02X}" for x in b))


HciFactory = Callable[[], Awaitable[tuple[object, object, Callable[[], Awaitable[None]]]]]


class BumbleConnection(Connection):
    def __init__(self, device, connection, peer) -> None:
        super().__init__()
        self.device = device
        self.connection = connection
        self.peer = peer
        self._chars: dict[str, object] = {}

    def _char(self, uuid: str):
        from bumble.core import UUID
        if uuid not in self._chars:
            found = self.peer.get_characteristics_by_uuid(UUID(uuid))
            if not found:
                raise AdapterError(f"The strap does not offer characteristic {uuid}")
            self._chars[uuid] = found[0]
        return self._chars[uuid]

    async def read(self, uuid: str) -> bytes:
        return bytes(await self.peer.read_value(self._char(uuid)))

    async def write(self, uuid: str, data: bytes) -> None:
        from bumble.att import ATT_Error
        try:
            await self.peer.write_value(self._char(uuid), data, with_response=True)
        except ATT_Error as e:
            # 0x05 insufficient authentication, 0x0F insufficient encryption
            if e.error_code not in (0x05, 0x0F):
                raise
            log.info("The strap asks for pairing; pairing now...")
            await asyncio.wait_for(self.connection.pair(), 30)
            await self.peer.write_value(self._char(uuid), data, with_response=True)

    async def subscribe(self, uuid: str, callback: Callable[[bytes], None]) -> None:
        await self.peer.subscribe(self._char(uuid), lambda value: callback(bytes(value)))

    async def close(self) -> None:
        if self.disconnected.is_set():
            return
        try:
            await asyncio.wait_for(self.connection.disconnect(), 5)
        except Exception as e:
            log.debug("disconnect: %r", e)


class UsbDongleBackend(Backend):
    def __init__(self, spec: str, hci_factory: HciFactory | None = None) -> None:
        self.spec = spec
        self._hci_factory = hci_factory or self._open_usb
        self._closer: Callable[[], Awaitable[None]] | None = None
        self.device = None

    async def _open_usb(self):
        from bumble.transport import open_transport
        _use_bundled_firmware()
        try:
            transport = await open_transport(_transport_name(self.spec))
        except Exception as e:
            text = str(e)
            if "not found" in text.lower():
                raise AdapterError(f"USB dongle {self.spec} not found. Is it plugged in?") from e
            raise AdapterError(_explain_usb_error(e)) from e
        return transport.source, transport.sink, transport.close

    async def open(self) -> None:
        from bumble.device import Device
        from bumble.keys import JsonKeyStore

        source, sink, self._closer = await self._hci_factory()
        address = _own_address(self.spec)
        self.device = Device.with_hci("Polar2LSL", address, source, sink)
        try:
            KEYS_FILE.parent.mkdir(parents=True, exist_ok=True)
            self.device.keystore = JsonKeyStore(str(address), str(KEYS_FILE))
        except Exception as e:
            log.debug("keystore unavailable: %r", e)
        try:
            await asyncio.wait_for(self.device.power_on(), 15)
        except asyncio.TimeoutError as e:
            raise AdapterError("The USB dongle did not respond when switched on. "
                               "Unplug it, plug it back in and try again.") from e

    async def close(self) -> None:
        if self._closer is not None:
            closer, self._closer = self._closer, None
            try:
                await asyncio.wait_for(closer(), 5)
            except Exception as e:
                log.debug("transport close: %r", e)
        self.device = None

    async def scan(self, timeout: float) -> list[FoundDevice]:
        from bumble.core import AdvertisingData

        found: dict[str, FoundDevice] = {}

        def on_adv(adv):
            name = (adv.data.get(AdvertisingData.COMPLETE_LOCAL_NAME)
                    or adv.data.get(AdvertisingData.SHORTENED_LOCAL_NAME) or "")
            if isinstance(name, bytes):
                name = name.decode(errors="replace")
            key = str(adv.address)
            prev = found.get(key)
            found[key] = FoundDevice(name or (prev.name if prev else ""), key, adv.rssi)

        self.device.on("advertisement", on_adv)
        try:
            await self.device.start_scanning(active=True)
            await asyncio.sleep(timeout)
            await self.device.stop_scanning()
        finally:
            self.device.remove_listener("advertisement", on_adv)
        return list(found.values())

    async def connect(self, address: str, timeout: float) -> Connection:
        from bumble.core import PhysicalTransport
        from bumble.device import Peer
        from bumble.hci import Address

        connection = await self.device.connect(
            _peer_address(address, Address), transport=PhysicalTransport.LE, timeout=timeout)
        peer = Peer(connection)
        conn = BumbleConnection(self.device, connection, peer)
        connection.on("disconnection", lambda *_: conn.disconnected.set())
        try:
            try:
                mtu = await asyncio.wait_for(peer.request_mtu(247), 10)
                log.debug("ATT MTU = %s", mtu)
            except Exception as e:
                log.warning("Could not raise the Bluetooth packet size (MTU): %r", e)
            await asyncio.wait_for(peer.discover_services(), 15)
            for service in list(peer.services):
                await asyncio.wait_for(peer.discover_characteristics(service=service), 15)
        except BaseException:
            await conn.close()
            raise
        return conn
