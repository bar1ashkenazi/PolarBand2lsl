"""
One-time Windows dongle setup: bind the dongle to WinUSB, or give it back.

  install()   runs the bundled wdi-simple.exe (part of libwdi, the library behind Zadig)
  restore()   pnputil removes the driver package made for this dongle - and only that one

The user only answers the Windows administrator prompt; there is no file to load
and nothing to choose.

libwdi: https://github.com/pbatard/libwdi (LGPL-3.0), Akeo Consulting.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
from pathlib import Path

from .dongles import Dongle, DongleState

log = logging.getLogger(__name__)

# ProgramData, not the home folder: libwdi cannot handle user names with
# non-Latin letters in the path.
SETUP_DIR = Path(os.environ.get("ProgramData") or Path.home()) / "Polar2LSL" / "dongle_setup"

ERROR_CANCELLED = 1223
SUCCESS_REBOOT_REQUIRED = 3010

class SetupError(Exception):
    """Setup failed, with a message meant for the user."""


def bundled(name: str) -> Path | None:
    """A tool inside the built .exe, or in vendor/ when running from source."""
    roots = [Path(sys._MEIPASS)] if getattr(sys, "_MEIPASS", None) else []
    roots.append(Path(__file__).resolve().parent.parent / "vendor")
    return next((r / name for r in roots if (r / name).is_file()), None)


def can_install() -> bool:
    return bundled("wdi-simple.exe") is not None


def _check_allowed(d: Dongle) -> None:
    """Last line of defence: never change the computer's own Bluetooth."""
    if d.builtin:
        raise SetupError("This is the computer's own Bluetooth, not a dongle. It was not changed.")


def install_args(d: Dongle, folder: Path) -> list[str]:
    name = re.sub(r"[^A-Za-z0-9 ._-]", "", d.name)[:60].strip() or "Bluetooth dongle"
    args = ["--vid", f"0x{d.vid:04X}", "--pid", f"0x{d.pid:04X}", "--type", "0",
            "--name", name, "--inf", f"polar_{d.vid:04x}_{d.pid:04x}.inf",
            "--dest", str(folder), "--timeout", "120000", "--silent"]
    if d.mi is not None:
        args += ["--iid", str(d.mi)]
    return args


def restore_args(d: Dongle) -> list[str]:
    """pnputil arguments removing this dongle's own driver package. Refuses anything
    that is not a package libwdi/Zadig made, so other lab devices are never affected."""
    if d.state is not DongleState.READY:
        raise SetupError("This dongle already works as a normal Bluetooth dongle.")
    if not re.fullmatch(r"oem\d+\.inf", d.inf, re.I) or d.inf_provider.lower() != "libwdi":
        raise SetupError("This dongle's driver was not installed by this app, so it was not changed.")
    return ["/delete-driver", d.inf, "/uninstall", "/force"]


def install(d: Dongle) -> None:
    """Blocking (call from a worker thread). Raises SetupError."""
    _check_allowed(d)
    tool = bundled("wdi-simple.exe")
    if tool is None:
        raise SetupError("The setup tool is missing from this copy of the app.")
    folder = SETUP_DIR / d.model.replace(":", "_")
    folder.mkdir(parents=True, exist_ok=True)
    code = run_as_admin(tool, install_args(d, folder), folder)
    log.info("Dongle setup for %s finished with code %d", d.model, code)
    if code != 0:
        raise SetupError(f"Windows could not set up the dongle (code {code}). Unplug it, plug it "
                         "into another USB port and try again. If it keeps failing, the "
                         "organization may block new drivers: ask IT.")


def restore(d: Dongle) -> None:
    """Blocking. Give the dongle back to Windows as normal Bluetooth."""
    _check_allowed(d)
    args = restore_args(d)
    pnputil = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "pnputil.exe"
    code = run_as_admin(pnputil, args, SETUP_DIR.parent)
    log.info("Dongle restore for %s (%s) finished with code %d", d.model, d.inf, code)
    if code not in (0, SUCCESS_REBOOT_REQUIRED):
        raise SetupError(f"Windows could not restore the dongle (code {code}).")


def run_as_admin(exe: Path, args: list[str], cwd: Path, timeout_s: int = 300) -> int:
    """Run a program with the Windows administrator prompt, wait, return its exit code."""
    import ctypes
    from ctypes import wintypes

    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG),
                    ("hwnd", wintypes.HWND), ("lpVerb", wintypes.LPCWSTR),
                    ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int),
                    ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE),
                    ("hProcess", wintypes.HANDLE)]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    cwd.mkdir(parents=True, exist_ok=True)
    info = ShellExecuteInfo(cbSize=ctypes.sizeof(ShellExecuteInfo),
                            fMask=0x00000040 | 0x00000100,   # NOCLOSEPROCESS | NOASYNC
                            lpVerb="runas", lpFile=str(exe),
                            lpParameters=subprocess.list2cmdline(args),
                            lpDirectory=str(cwd), nShow=0)
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.get_last_error()
        if error == ERROR_CANCELLED:
            raise SetupError("Administrator approval was not given, so nothing was changed.")
        raise SetupError(f"Windows could not start the setup (error {error}).")
    try:
        if kernel32.WaitForSingleObject(info.hProcess, timeout_s * 1000) != 0:
            raise SetupError("The setup is taking too long. Unplug the dongle and plug it back in.")
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return ctypes.c_int32(code.value).value
    finally:
        kernel32.CloseHandle(info.hProcess)
