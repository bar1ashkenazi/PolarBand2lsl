# Design notes

For people who want to read or change the code. To use the app, see the [README](../README.md).

## How it works
- Dongle status comes from the driver Windows has bound (`Service` = WINUSB or BTHUSB). The dongle
  is then really opened once before the app says "Dongle ready".
- Protection of the built-in Bluetooth: Windows' container id, Intel vendor id, and (for adapters
  never set up here) being plugged in while the app runs. `install` and `restore` refuse built-in
  adapters.
- One LSL outlet per session. Every Bluetooth step has a timeout. A dropped link, or 5 s without
  data, triggers a reconnect.
- Bumble needs MTU >= 232 for 73-sample ECG frames; the app requests 247.
- WinUSB allows one user at a time, so the window never runs two dongle jobs at once.

## Known limits
- The automated tests use a simulated strap and dongle. They cannot check Windows drivers or a real
  Bluetooth link; that needs a manual test on Windows.
- `wdi-simple.exe` (the setup tool) and the app are not signed. The administrator prompt says
  "Unknown publisher", and Defender, SmartScreen or AppLocker may block them.
- Restore uses `pnputil`. If several driver packages exist for a dongle (for example because Zadig
  was also used), Windows may fall back to the next one; then Restore must be pressed again.
- `requirements.txt` sets minimum versions only, so a new build may contain newer libraries than an
  earlier build of the same version.

## Manual test checklist (Windows, real strap and dongle)
- No dongle plugged in: the app must not offer to set up the built-in Bluetooth.
- New dongle: plug in > Set up > approve > Dongle ready. Declining approval changes nothing.
- Scan, choose the strap, stream: about 130 samples/s. Back is disabled until Stop.
- Returning user: close the app, unplug, restart Windows, plug in (also into another port), start
  the app: straight to Dongle ready.
- Undone setup: Device Manager > update driver > normal Bluetooth driver; the app must offer repair.
- Second dongle of another model.
- Unplug and re-plug while streaming: continues by itself.
- Restore dongle: works as normal Bluetooth again; built-in Bluetooth unaffected throughout.
