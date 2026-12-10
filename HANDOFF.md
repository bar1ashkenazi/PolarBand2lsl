# Handoff: testing on Windows with real hardware

For the Claude session (or person) picking this up on the lab's Windows laptop.

## Goal
Stream Polar H10 ECG to LSL on Windows **through a USB Bluetooth dongle, not the
laptop's built-in Bluetooth**. The app must never freeze. On disconnect it must say
so and reconnect automatically. Other labs should be able to use other dongles too.

## State
- Everything in `polar2lsl/` was rewritten (see README for features). It was
  developed on macOS and **tested only in simulation** (Bumble virtual link + fake
  H10 in `tests/fake_h10.py`). `python -m pytest tests` passes (6 tests).
- **Not yet tested:** a real H10, a real dongle, Windows, bleak's Windows backend,
  and building the .exe on Windows (`build_exe.bat`; the spec built fine on macOS).

## Key decisions
- **Dongle path = Google Bumble** (`backends/usb_dongle.py`), talking HCI over USB
  via libusb. It bypasses the OS Bluetooth stack, so the program uses the dongle
  regardless of the built-in adapter. On Windows the dongle needs the **WinUSB driver
  via Zadig** (README). Don't apply it to the built-in adapter (often Intel 8087:xxxx).
  - Fallback if Bumble can't drive the dongle: choose "Computer's built-in Bluetooth"
    in the app (bleak) after disabling the internal adapter in Device Manager, so
    Windows uses the dongle.
- **Built-in path = bleak** (`backends/system_ble.py`).
- **Adapter ids:** `system`, or `usb:VVVV:PPPP[#n]` (Bumble USB spec).
- **Reconnect engine** (`streamer.py`): one LSL outlet for the whole session; each
  attempt opens the backend, connects, starts ECG, and streams. A dropped link or
  5 s without data ends the attempt and triggers a retry. Every step has a timeout.
  Stop works mid-attempt.
- **ECG start sequence:** subscribe PMD control (indications) and PMD data first,
  then write the start command and check the control-point reply. "Already in
  state" means: stop, then start again.
- **Timestamps:** taken from the strap's clock, mapped to the LSL clock using the
  minimum observed delay over 30 s (`protocol.Timestamper`).
- **Bumble needs MTU ≥ 232** for 73-sample ECG frames; we request 247. If ECG starts
  but no data arrives, check the MTU line in Diagnostic mode first.
- The dongle backend uses a fixed own address per dongle and stores bond keys in
  `~/Polar2LSL/bluetooth_keys.json`, in case the strap asks for pairing.

## Things likely to need fixing on real hardware
1. Some dongles (Realtek, Intel) need vendor firmware. Bumble auto-loads drivers
   but may need firmware files. Watch for errors around power-on.
2. libusb error wording on Windows → check `_explain_usb_error` gives the right advice.
3. Real H10 pairing/encryption behaviour on the dongle path (`BumbleConnection.write`
   pairs on ATT 0x05/0x0F).
4. Whether the H10 really starts ECG right after reconnecting, especially when the
   previous session didn't send ECG stop.
5. PyInstaller: bleak's WinRT packages and libusb DLL included in the .exe.

## Test checklist
- `python Polar2LSL.py --list-adapters` shows the dongle as ready (after Zadig).
- Scan finds "Polar H10 XXXXXXXX"; streaming shows ~130 samples/s and heart rate.
- Record in LabRecorder: data continuous, timestamps evenly spaced.
- Walk out of range / cover the dongle → "Disconnected - reconnecting" → resumes alone.
- Take the strap off (goes silent) → watchdog reconnects when worn again.
- Unplug and re-plug the dongle while streaming → recovers.
- Stop and closing the window always respond within a few seconds.
- Build the .exe with `build_exe.bat` and repeat a quick stream test with it.
