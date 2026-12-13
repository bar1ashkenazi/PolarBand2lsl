"""
Which USB Bluetooth dongles are plugged in, and can we use them?

Windows: read from the registry and the Plug and Play manager, i.e. what Windows
itself says about the device - above all which driver it has bound ("service"):
    WINUSB          set up for this app
    BTHUSB / other  Windows is using it as normal Bluetooth -> needs setup
macOS / Linux: no driver change is needed, so any dongle libusb sees is usable.

Built-in adapters: many laptops' own Bluetooth is *also* a USB device. Changing its
driver would take Bluetooth away from the whole computer, so such a device must
never be offered for setup. Three independent checks:
  1. Windows marks it as part of the computer itself (container id below)
  2. it is an Intel 8087 device (Intel makes built-in adapters, not dongles)
  3. it has not been seen being plugged in while the app was running
"""
from __future__ import annotations

import enum
import logging
import re
import sys
from dataclasses import dataclass

log = logging.getLogger(__name__)

BT_COMPAT_ID = re.compile(r"class_e0&subclass_01&prot_01", re.I)
HW_ID = re.compile(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})(?:&MI_([0-9A-F]{2}))?", re.I)
THIS_COMPUTER = "{00000000-0000-0000-ffff-ffffffffffff}"   # container id of built-in parts
INTEL = 0x8087


class DongleState(enum.Enum):
    READY = "ready"              # the right driver is bound
    NEEDS_SETUP = "needs setup"  # Windows uses it as ordinary Bluetooth


@dataclass(frozen=True)
class Dongle:
    key: str                     # unique per plugged-in device
    vid: int
    pid: int
    state: DongleState
    name: str = ""
    mi: int | None = None        # interface number, for multi-function dongles
    service: str = ""            # Windows driver service
    builtin: bool = False
    supported: bool = True       # standard Bluetooth USB interface
    inf: str = ""                # Windows driver package, e.g. "oem12.inf"
    inf_provider: str = ""

    @property
    def model(self) -> str:
        return f"{self.vid:04x}:{self.pid:04x}"

    @property
    def adapter_id(self) -> str:
        return f"usb:{self.model}"

    def label(self) -> str:
        return f"{self.name or 'Bluetooth dongle'} [{self.model}]"


# ----------------------------------------------------------------- Windows
def dongle_from_registry(path: str, values: dict, driver: dict) -> Dongle | None:
    """Pure function: one Enum\\USB entry -> Dongle, or None if it is not Bluetooth."""
    m = HW_ID.search(path)
    if not m:
        return None
    service = str(values.get("Service") or "").upper()
    compat = values.get("CompatibleIDs") or []
    if isinstance(compat, str):
        compat = [compat]
    standard = any(BT_COMPAT_ID.search(c) for c in compat)
    if not (service == "BTHUSB" or standard):
        return None
    vid, pid = int(m[1], 16), int(m[2], 16)
    # DeviceDesc looks like "@oem12.inf,%devicename%;Mercusys USB dongle"
    desc = str(values.get("DeviceDesc") or "").rsplit(";", 1)[-1]
    from .backends.usb_dongle import KNOWN_VENDORS
    vendor = KNOWN_VENDORS.get(vid)
    ready = service == "WINUSB"
    return Dongle(
        key=path.upper(), vid=vid, pid=pid, mi=int(m[3], 16) if m[3] else None,
        state=DongleState.READY if ready else DongleState.NEEDS_SETUP,
        name=f"{vendor} USB dongle" if vendor else desc, service=service, supported=standard,
        builtin=(vid == INTEL or str(values.get("ContainerID") or "").lower() == THIS_COMPUTER),
        inf=str(driver.get("InfPath") or ""), inf_provider=str(driver.get("ProviderName") or ""))


def _windows_dongles() -> list[Dongle]:
    import ctypes
    import winreg

    def read(root: str, names) -> dict:
        out = {}
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as k:
                for n in names:
                    try:
                        out[n] = winreg.QueryValueEx(k, n)[0]
                    except OSError:
                        pass
        except OSError:
            pass
        return out

    def subkeys(root: str) -> list[str]:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as k:
                return [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
        except OSError:
            return []

    cfgmgr = ctypes.WinDLL("cfgmgr32")

    def present(instance: str) -> bool:
        """The registry remembers every device ever used; is this one plugged in now?"""
        node = ctypes.c_uint32()
        return cfgmgr.CM_Locate_DevNodeW(ctypes.byref(node), ctypes.c_wchar_p(instance), 0) == 0

    ccs = r"SYSTEM\CurrentControlSet"
    result = []
    for dev in subkeys(ccs + r"\Enum\USB"):
        if not HW_ID.search(dev):
            continue
        for inst in subkeys(rf"{ccs}\Enum\USB\{dev}"):
            path = rf"USB\{dev}\{inst}"
            values = read(rf"{ccs}\Enum\{path}",
                          ("Service", "CompatibleIDs", "DeviceDesc", "ContainerID", "Driver"))
            driver = (read(rf"{ccs}\Control\Class\{values['Driver']}", ("InfPath", "ProviderName"))
                      if values.get("Driver") else {})
            d = dongle_from_registry(path, values, driver)
            if d and present(path):
                result.append(d)
    return result


# ------------------------------------------------------------- macOS / Linux
def _libusb_dongles() -> list[Dongle]:
    from .backends.usb_dongle import KNOWN_VENDORS, _is_bt_hci, _libusb

    usb1 = _libusb()
    result = []
    with usb1.USBContext() as ctx:
        for dev in ctx.getDeviceIterator(skip_on_error=True):
            if not _is_bt_hci(dev):
                continue
            vid = dev.getVendorID()
            result.append(Dongle(
                key=f"{dev.getBusNumber()}-{dev.getDeviceAddress()}", vid=vid,
                pid=dev.getProductID(), state=DongleState.READY,
                name=f"{KNOWN_VENDORS[vid]} USB dongle" if vid in KNOWN_VENDORS else "",
                builtin=vid in (INTEL, 0x05AC)))   # Intel, Apple
    return result


def list_dongles() -> list[Dongle]:
    return _windows_dongles() if sys.platform == "win32" else _libusb_dongles()


# ----------------------------------------------------------------- tracking
class DongleTracker:
    """
    Turns repeated list_dongles() results into "the dongle to use now".

    A dongle that still needs setup is only offered once we know it really is a
    dongle: it was plugged in while the app was running, or this computer has
    set up that model before.
    """

    def __init__(self, known_models: set[str] | None = None) -> None:
        self.known_models = set(known_models or ())
        self._previous: set[str] | None = None
        self._plugged_in: set[str] = set()
        self.current: Dongle | None = None
        self.unconfirmed: list[Dongle] = []   # may be a dongle: ask to re-plug it

    def update(self, present: list[Dongle]) -> Dongle | None:
        keys = {d.key for d in present}
        if self._previous is not None:
            self._plugged_in |= keys - self._previous
        # WinUSB on a Bluetooth device means someone already set it up as a dongle.
        self._plugged_in |= {d.key for d in present if d.state is DongleState.READY}
        self._plugged_in &= keys
        self._previous = keys

        usable, self.unconfirmed = [], []
        for d in present:
            if d.builtin:
                continue
            if (d.state is DongleState.READY or d.key in self._plugged_in
                    or d.model in self.known_models):
                usable.append(d)
            else:
                self.unconfirmed.append(d)

        # Ready ones first; among equals stay with the one already in use.
        previous = self.current.key if self.current else None
        usable.sort(key=lambda d: (not d.supported, d.state is not DongleState.READY, d.key != previous))
        self.current = usable[0] if usable else None
        return self.current
