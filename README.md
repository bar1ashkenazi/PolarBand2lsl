# PolarBand2lsl

Stream raw ECG (130 Hz) from a **Polar H10** chest strap to a
[Lab Streaming Layer](https://github.com/sccn/labstreaminglayer) stream, so
it can be recorded with [LabRecorder](https://github.com/labstreaminglayer/App-LabRecorder/releases).

This is a reworked version of [markspan/PolarBand2lsl](https://github.com/markspan/PolarBand2lsl).
What's new:

- **Uses a USB Bluetooth dongle directly** (or the computer's built-in Bluetooth, your choice).
  Works with most standard USB Bluetooth dongles, not one specific model.
- **Never freezes, reconnects automatically.** If the strap disconnects or stops
  sending data for 5 seconds, the app says so and keeps reconnecting until you press Stop.
  The LSL stream stays open the whole time, so a running LabRecorder recording just
  continues (with a gap where data was missing).
- **Clear messages** on screen and in a log file, plus a *Diagnostic mode* for troubleshooting.
- **Accurate timestamps**: each sample is timestamped from the strap's own clock,
  not from when Bluetooth happened to deliver it.
- Status panel: heart rate, battery, samples/s, time since last data, reconnect count.

## Easiest: the ready-made app (Windows, nothing to install)

`PolarGUI.exe` contains Python, all libraries and the dongle setup tool.
Copy it to any Windows computer and double-click it.

1. Plug in the USB Bluetooth dongle and start `PolarGUI.exe`.
2. **First time on a computer:** the app opens *One-time dongle setup* by itself
   (or press **Set up dongle...**). Follow its 5 steps: it opens Zadig already
   prepared for your dongle. This step needs **administrator rights** once per
   computer; without them, press *Copy instructions* and send the text to IT.
3. Put the strap on, press **Scan**, then **Start streaming**.

To make the .exe yourself, run `build_exe.bat` on a Windows computer with Python
(it downloads Zadig and checks it). The result is in `dist\`.

## Running from source (Windows)

1. Install [Python 3.12+](https://www.python.org/downloads/) (tick *Add python.exe to PATH*).
2. In this folder, open a terminal and run:
   ```
   pip install -r requirements.txt
   ```
3. **One-time dongle setup** (see below), then plug in the dongle.
4. Put the strap on (moisten the electrodes) and make sure it is not connected
   to a phone or the Polar app.
5. Start the app:
   ```
   python PolarGUI.py
   ```
6. Choose your dongle under *Bluetooth adapter*, press **Scan**, then **Start streaming**.

To build stand-alone `PolarGUI.exe` / `Polar2LSL.exe` files, run `build_exe.bat`.

## One-time dongle setup on Windows (WinUSB driver)

To use the dongle directly, Windows must hand it over to this app. You do this
once per dongle with the free tool **Zadig**:

1. Plug in the dongle. Download and run [Zadig](https://zadig.akeo.ie/).
2. *Options* → tick **List All Devices**.
3. Pick your **USB dongle** from the list. Its USB ID (e.g. `0A12 0001`) is shown;
   this app shows the same ID in its adapter list.
   ⚠ Do **not** pick the laptop's built-in Bluetooth (often *Intel Wireless Bluetooth*).
4. Select **WinUSB** as the target driver and press **Replace Driver**.

Until this is done the app lists the dongle as *not ready* and says why.
To undo it: Device Manager → the dongle → *Uninstall device* (tick *delete the driver*),
then re-plug it.

On macOS and Linux no driver change is needed (on Linux you may need a udev rule or `sudo`).

**Not using a dongle?** Choose *Computer's built-in Bluetooth*. No setup is needed then.

## Command line

```
python Polar2LSL.py --list-adapters
python Polar2LSL.py --adapter usb:0a12:0001 --scan
python Polar2LSL.py --adapter usb:0a12:0001 -a C9:09:F1:4C:AA:4D -s PolarBand
python Polar2LSL.py --adapter usb:0a12:0001 --debug       (diagnostic mode)
```
Without `-a` it connects to the nearest H10. Stop with Ctrl+C.

## Logs and settings

Logs: `%USERPROFILE%\Polar2LSL\logs\` (button *Open log folder* in the app).
The app remembers the last adapter, strap and stream name.

## Troubleshooting

| Message | What to do |
|---|---|
| *Windows is still using this dongle* | Do the Zadig step above. |
| *Strap not found / did not answer* | Wear the strap with moist electrodes; disconnect it from phones and other apps (the H10 allows only 2 connections). |
| *The dongle did not respond when switched on* | Unplug and re-plug the dongle. Some dongles (some Realtek/Intel models) need extra firmware; try another dongle or report the USB ID. |
| *The strap refused to start ECG: device in charger* | Take the H10 off the charger. |
| Frequent reconnects | Move the dongle closer (a short USB extension cable helps a lot). |

## Tests (no hardware needed)

```
pip install pytest
python -m pytest tests -v
```
The tests run the full program against a simulated H10 and a simulated dongle,
including forced disconnects and silent periods.

## Analysis scripts

`getIBI.m` / `PolarIBI.m` (MATLAB) detect R-peaks and inter-beat intervals in
recorded `.xdf` files; `data.xdf` / `longerdata.xdf` are example recordings.
Based on the [MATLAB R-wave detection example](https://nl.mathworks.com/help/wavelet/ug/r-wave-detection-in-the-ecg.html)
and the IBI interpolation by A.R. van Roon (CARSPAN). They need
[xdf-Matlab](https://github.com/xdf-modules/xdf-Matlab) and the Signal Processing Toolbox.

## Credits

Original by M.M. Span (m.m.span@rug.nl), based on code by
[Pareeknikhil](https://towardsdatascience.com/creating-a-data-stream-with-polar-device-a5c93c9ccc59).
USB dongle support uses Google's [Bumble](https://github.com/google/bumble);
built-in Bluetooth uses [bleak](https://github.com/hbldh/bleak). License: GPL-3.0 (see LICENSE).
