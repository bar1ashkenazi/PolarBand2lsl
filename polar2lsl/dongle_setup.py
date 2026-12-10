"""
One-time Windows dongle setup: give the dongle the WinUSB driver with Zadig.

Zadig (https://zadig.akeo.ie, GPL-3.0, by Akeo Consulting) ships inside the app.
It has no silent mode, so we prepare it as far as possible:
  - zadig.ini next to it: WinUSB preselected, all devices listed, close on success
  - a preset file for exactly this dongle (Device -> Load Preset Device)
and start it with the Windows administrator prompt. The user then loads the
preset and presses "Replace Driver"/"Install Driver".
"""
from __future__ import annotations

import ctypes
import logging
import platform
import shutil
import sys
from pathlib import Path

log = logging.getLogger(__name__)

SETUP_DIR = Path.home() / "Polar2LSL" / "dongle_setup"

ZADIG_INI = """\
[general]
advanced_mode = false
exit_on_success = true
log_level = 1

[device]
list_all = true
include_hubs = false
trim_whitespaces = true

[driver]
; 0 = WinUSB
default_driver = 0
extract_only = false

[security]
disable_cert_install_warning = false
"""


def is_windows() -> bool:
    return platform.system() == "Windows"


def bundled_zadig() -> Path | None:
    """zadig.exe inside the built .exe, or in vendor/ when running from source."""
    roots = []
    if getattr(sys, "_MEIPASS", None):
        roots.append(Path(sys._MEIPASS))
    roots.append(Path(__file__).resolve().parent.parent / "vendor")
    for root in roots:
        p = root / "zadig.exe"
        if p.is_file():
            return p
    return None


def parse_spec(adapter_id: str) -> tuple[int, int]:
    """'usb:2c4e:0115#1' -> (0x2c4e, 0x0115)"""
    spec = adapter_id.split(":", 1)[1] if adapter_id.startswith("usb:") else adapter_id
    spec = spec.split("#", 1)[0]
    vid, pid = spec.split(":")
    return int(vid, 16), int(pid, 16)


def preset_name(vid: int, pid: int) -> str:
    return f"polar_dongle_{vid:04X}_{pid:04X}.cfg"


def prepare(vid: int, pid: int, description: str) -> Path:
    """Copy Zadig and write its settings + a preset for this dongle. Returns the folder."""
    src = bundled_zadig()
    if src is None:
        raise FileNotFoundError("Zadig is not included in this copy of the app.")
    SETUP_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, SETUP_DIR / "zadig.exe")
    (SETUP_DIR / "zadig.ini").write_text(ZADIG_INI)
    desc = description.replace('"', "'")
    (SETUP_DIR / preset_name(vid, pid)).write_text(
        "# Polar2LSL: Bluetooth dongle to switch to WinUSB\n"
        "[device]\n"
        f'  Description = "{desc}"\n'
        f"  VID = 0x{vid:04X}\n"
        f"  PID = 0x{pid:04X}\n")
    return SETUP_DIR


def launch(folder: Path) -> None:
    """Start Zadig with the administrator prompt. Raises on failure or refusal."""
    exe = folder / "zadig.exe"
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", str(exe), None, str(folder), 1)
    if rc <= 32:
        if rc == 5:   # SE_ERR_ACCESSDENIED: prompt cancelled or not allowed
            raise PermissionError(
                "Windows did not allow Zadig to start. It needs administrator rights: "
                "ask someone with an admin account (e.g. IT) to do this step.")
        raise OSError(f"Could not start Zadig (code {rc}).")
    log.info("Zadig started from %s", folder)


def steps_text(vid: int, pid: int) -> str:
    return (
        "This is needed once per computer. It lets the app use the dongle directly.\n\n"
        "1. Press 'Open Zadig' below. Windows asks for administrator permission - allow it.\n"
        "   (No admin rights? Ask IT to do these steps; 'Copy instructions' gives them the text.)\n"
        "2. In Zadig: menu Device -> Load Preset Device, and open the file\n"
        f"   {preset_name(vid, pid)}\n"
        f"   from the folder {SETUP_DIR}\n"
        f"3. Check that the USB ID says {vid:04X} {pid:04X} and the driver on the right is WinUSB.\n"
        "4. Press 'Replace Driver' (or 'Install Driver') and wait until Zadig closes.\n"
        "5. Unplug the dongle, plug it back in, then press 'Check again'.\n\n"
        "After this, the dongle only works with this app (not as normal Bluetooth) on this\n"
        "computer. To undo: Device Manager -> the dongle -> Uninstall device (tick 'delete\n"
        "the driver'), then re-plug it.")


def it_instructions(vid: int, pid: int) -> str:
    return (
        "Polar2LSL needs the WinUSB driver on a USB Bluetooth dongle "
        f"(USB ID {vid:04X}:{pid:04X}), once per computer.\n"
        "With an administrator account: run Zadig (https://zadig.akeo.ie), Options -> List All Devices, "
        f"select the device with USB ID {vid:04X} {pid:04X} (NOT the built-in Intel/Realtek Bluetooth), "
        "choose WinUSB and press Replace Driver.\n"
        f"Zadig and a preset file are also in: {SETUP_DIR}")
