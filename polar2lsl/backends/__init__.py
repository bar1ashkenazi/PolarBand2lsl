"""
Adapter selection.

Adapter ids:
  "system"          the computer's own Bluetooth (via the operating system)
  "usb:VVVV:PPPP"   a USB dongle, driven directly (VVVV:PPPP = USB vendor:product id)
  "usb:VVVV:PPPP#N" the N-th of several identical dongles (0-based)
"""
from __future__ import annotations

from dataclasses import dataclass

from .base import AdapterError, Backend, Connection, FoundDevice

SYSTEM = "system"


@dataclass
class AdapterChoice:
    id: str
    label: str
    ready: bool = True
    note: str = ""

    def display(self) -> str:
        return self.label if self.ready else f"{self.label} - not ready"


def list_adapters() -> list[AdapterChoice]:
    choices = [AdapterChoice(SYSTEM, "Computer's built-in Bluetooth")]
    from .usb_dongle import list_usb_adapters
    for a in list_usb_adapters():
        choices.append(AdapterChoice(f"usb:{a.spec}", a.label, a.ready, a.note))
    return choices


def make_backend(adapter_id: str) -> Backend:
    if adapter_id == SYSTEM:
        from .system_ble import SystemBackend
        return SystemBackend()
    if adapter_id.startswith("usb:"):
        from .usb_dongle import UsbDongleBackend
        return UsbDongleBackend(adapter_id[4:])
    raise AdapterError(f"Unknown adapter '{adapter_id}'. Use 'system' or 'usb:VVVV:PPPP'.")


__all__ = ["AdapterChoice", "AdapterError", "Backend", "Connection", "FoundDevice",
           "SYSTEM", "list_adapters", "make_backend"]
