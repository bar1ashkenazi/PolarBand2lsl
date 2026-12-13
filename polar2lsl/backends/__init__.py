"""
Adapter selection.

Adapter ids:
  "system"          the computer's own Bluetooth (via the operating system)
  "usb:VVVV:PPPP"   a USB dongle, driven directly (VVVV:PPPP = USB vendor:product id)
  "usb:VVVV:PPPP#N" the N-th of several identical dongles (0-based)
"""
from __future__ import annotations

from dataclasses import dataclass

from .base import (AdapterError, Backend, Connection, FoundDevice, NoDongleError,
                   UnsupportedDongleError)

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
    """For the command line. The app's window only ever uses dongles."""
    from ..dongles import DongleState, list_dongles
    choices = []
    for d in list_dongles():
        if d.builtin:
            continue
        ready = d.state is DongleState.READY
        choices.append(AdapterChoice(d.adapter_id, d.label(), ready,
                                     "" if ready else "needs the one-time setup: open the app"))
    choices.append(AdapterChoice(SYSTEM, "Computer's built-in Bluetooth"))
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
           "NoDongleError", "UnsupportedDongleError",
           "SYSTEM", "list_adapters", "make_backend"]
