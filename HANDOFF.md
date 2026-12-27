# Handoff: testing on Windows with real hardware

## State
Streaming through a dongle worked on real hardware (Windows 11, Mercusys 2C4E:0115 + H10) at
commit c9e70f1. After that came the three-screen window, automatic dongle detection, one-button
setup/repair and restore. **These newer parts are tested only in simulation** (`python -m pytest
tests`), because they need Windows and a real dongle.

## Never tried on Windows
1. `.github/workflows/build.yml`: compiling `wdi-simple.exe` and the .exe.
2. `dongle_setup.install`: does it bind WinUSB silently, with only the administrator prompt?
3. `dongle_setup.restore`: pnputil. If several packages exist for the dongle (e.g. Zadig was
   also used), Windows may fall back to the next one; then Restore must be pressed again.
4. `dongles._windows_dongles`: registry reading, and that the computer's own Bluetooth is
   recognised as built-in (`builtin=True`) or at least not offered without a re-plug.
5. Firmware for Realtek chips other than RTL8761B.

6. `wdi-simple.exe` is self-built and unsigned (Zadig was signed): the administrator prompt will say
   "Unknown publisher", and Defender, SmartScreen or AppLocker may block it.

## Test checklist
- **Start here, the original failure:** a dongle that was already set up was not recognised later,
  and the cause was never confirmed. Use the Mercusys dongle already on WinUSB: start the new app
  cold, then after a re-plug, then after a restart. Each time expect "Dongle ready". If not, keep
  that day's log file: it shows whether Windows undid the driver or the dongle failed to open.
- Before any setup, with no dongle: the app must not offer to set up the built-in Bluetooth. Check
  "Not confirmed as a dongle" and "Dongle" in the log.
- New dongle: plug in > Set up > approve > Dongle ready. Declining approval changes nothing.
- Scan, choose the strap, stream: about 130 samples/s. Back is disabled until Stop.
- **The returning user:** close the app, unplug, restart Windows, plug in (also into another
  port), start the app: straight to Dongle ready. Repeat after a Windows Update.
- Undone setup: Device Manager > update driver > normal Bluetooth driver; the app must offer repair.
- Second dongle of another model. Unplug/re-plug while streaming: continues by itself.
- Restore dongle: works as normal Bluetooth again; built-in Bluetooth unaffected throughout.

## Design notes
- Dongle status comes from the driver Windows has bound (`Service` = WINUSB or BTHUSB), then the
  dongle is really opened once before "Dongle ready".
- Built-in protection: Windows' container id, Intel vendor id, and (for adapters never set up
  here) being plugged in while the app runs. `install`/`restore` refuse built-in adapters.
- One LSL outlet per session; every Bluetooth step has a timeout; a dropped link or 5 s without
  data triggers a reconnect.
- Bumble needs MTU >= 232 for 73-sample ECG frames; we request 247.
- WinUSB allows one user at a time, so the window never runs two dongle jobs at once.
