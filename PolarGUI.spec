# PyInstaller build recipe. On Windows run build_exe.bat (or: pyinstaller PolarGUI.spec)
from PyInstaller.utils.hooks import collect_all

datas, binaries, hiddenimports = [("icon.ico", ".")], [], []
import os
if os.path.isfile("vendor/wdi-simple.exe"):   # one-time dongle setup (Windows)
    binaries.append(("vendor/wdi-simple.exe", "."))
if os.path.isdir("vendor/rtk_firmware"):   # Realtek dongle firmware (many brands use Realtek chips)
    datas.append(("vendor/rtk_firmware", "rtk_firmware"))
# bleak's Windows backend lives in the winrt* packages; missing ones are skipped
for pkg in ("bumble", "bleak", "pylsl", "libusb_package", "usb1", "winrt", "bleak_winrt"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    datas += d; binaries += b; hiddenimports += h


def program(script, name, console):
    a = Analysis([script], datas=datas, binaries=binaries, hiddenimports=hiddenimports)
    pyz = PYZ(a.pure)
    return EXE(pyz, a.scripts, a.binaries, a.datas, name=name, console=console,
               icon="icon.ico", upx=False)


import re
version = re.search(r'__version__ = "(.+?)"', open("polar2lsl/__init__.py", encoding="utf-8").read())[1]
gui = program("PolarGUI.py", f"PolarLive-{version}", console=False)
cli = program("Polar2LSL.py", "Polar2LSL", console=True)
