# Polar Live 2.1 (PolarBand2lsl)

Stream raw ECG (130 Hz) from a **Polar H10** chest strap to a
[Lab Streaming Layer](https://github.com/sccn/labstreaminglayer) stream, so
it can be recorded with [LabRecorder](https://github.com/labstreaminglayer/App-LabRecorder/releases).

This is a reworked version of [markspan/PolarBand2lsl](https://github.com/markspan/PolarBand2lsl).
What's new:

- **Uses a USB Bluetooth dongle directly**, never the computer's built-in Bluetooth.
  Meant for ordinary shop-bought dongles, not one specific model.
- **Three simple screens**: dongle, strap, stream. Dongles are detected automatically and
  set up with one button.
- **Never freezes, reconnects automatically.** If the strap disconnects or stops
  sending data for 5 seconds, the app says so and keeps reconnecting until you press Stop.
  The LSL stream stays open the whole time, so a running LabRecorder recording just
  continues (with a gap where data was missing).
- **Clear messages** on screen, and a daily log file for troubleshooting.
- **Accurate timestamps**: each sample is timestamped from the strap's own clock,
  not from when Bluetooth happened to deliver it.
- **Baseline timer**: total, connected and disconnected time, and the number of dropouts.
- Live ECG, heart rate, battery, samples/s, reconnect count.

## Using the app (Windows)

`PolarLive-2.1.exe` contains everything. There is nothing to install and no file to load.

1. **Dongle.** Start the app and plug in the dongle. It shows *Dongle ready*, or
   *Dongle needs setup*: then press **Set up this dongle** and choose Yes when Windows asks
   for administrator approval. If the app asks you to unplug the dongle and plug it back in,
   do so: this is how it tells the dongle from the computer's own Bluetooth.
2. **Strap.** Wear the strap with moist electrodes, press **Scan** and choose the ID that is
   printed on the strap.
3. **Stream.** Press **Start streaming**. You cannot go back while streaming; press **Stop**
   first to change the dongle or the strap. The LSL stream is named after the strap
   (`PolarH10_ABCD1234`), so LabRecorder's list shows which one it is; you can type another name.
4. **Baseline** (optional). Press **Start baseline** while ECG is arriving, and **Stop baseline**
   at the end. *Connected* means ECG was really arriving; a silence of more than 2 seconds counts as
   disconnected, from the last data received. It is independent of LabRecorder.

**Next time**, the app asks Windows whether the dongle is still set up, and if so goes straight
to *Dongle ready*. If Windows has undone the setup, the app says so and the same button repairs
it (this needs administrator approval again).

Once set up, a dongle works only with this app on that computer. **Restore dongle** makes it a
normal Bluetooth dongle again. The computer's built-in Bluetooth is never used or changed.

How the setup works: it assigns Microsoft's WinUSB driver to that dongle with
[libwdi](https://github.com/pbatard/libwdi), the library behind Zadig. libwdi signs the driver
package with a certificate it creates on the computer; some IT departments block that.

### Tested dongles

| Dongle | USB ID | Result |
|---|---|---|
| Mercusys (Realtek RTL8761B) | 2C4E:0115 | Streams, no loss (set up with Zadig, earlier version) |

## Building the .exe

On GitHub: *Actions* > *Build Windows app* > *Run workflow*, then download `PolarLive-windows`.
It compiles the setup tool from libwdi's source, which `build_exe.bat` alone cannot do.

## Running from source

```
pip install -r requirements.txt
python tools/fetch_firmware.py
python PolarGUI.py
```
On Windows the dongle setup button needs `vendor\wdi-simple.exe` from the GitHub build. On macOS
and Linux no dongle setup is needed (on Linux you may need a udev rule or `sudo`).

## Command line

```
python Polar2LSL.py --list-adapters
python Polar2LSL.py --adapter usb:0a12:0001 --scan
python Polar2LSL.py --adapter usb:0a12:0001 -a C9:09:F1:4C:AA:4D -s MyStream
python Polar2LSL.py --adapter usb:0a12:0001 --debug       (diagnostic mode)
```
Without `--adapter` it uses the dongle that is plugged in, and without `-a` the nearest H10.
Stop with Ctrl+C.

## Logs and settings

Logs: `%USERPROFILE%\Polar2LSL\logs\`, one small file per day, never deleted. Every baseline adds a
line to `baselines.csv` in the same folder.

The **Logs** menu opens today's log or the folder, and changes the folder. Files already saved stay
where they are. If the chosen folder is missing or cannot be used later, the app falls back to the one above.
The app also remembers the stream name (if you changed it) and which dongle models it has set up.

## Troubleshooting

| Message | What to do |
|---|---|
| *Dongle needs setup* | Press the button. If it keeps failing, IT may block new drivers. |
| *Dongle not supported* | Try another dongle, and send us that day's log file. |
| *Strap not found / did not answer* | Wear the strap with moist electrodes; disconnect it from phones and other apps (the H10 allows only 2 connections). |
| *The dongle did not respond when switched on* | Unplug and re-plug the dongle. If it keeps happening, try another dongle. |
| *The strap refused to start ECG: device in charger* | Take the H10 off the charger. |
| Frequent reconnects | Move the dongle closer (a short USB extension cable helps a lot). |

## Tests (no hardware needed)

```
pip install pytest
python -m pytest tests -v
```
The tests run the full program against a simulated H10 and a simulated dongle,
including forced disconnects and silent periods.

## Code layout

| Path | What it is |
|---|---|
| `PolarGUI.py`, `Polar2LSL.py` | Start the window / the command-line version |
| `polar2lsl/gui.py`, `cli.py` | The window and the command line |
| `polar2lsl/streamer.py` | Connects, reconnects and sends ECG to LSL |
| `polar2lsl/protocol.py` | Decodes the strap's data and timestamps |
| `polar2lsl/dongles.py`, `dongle_setup.py` | Finds dongles; sets up and restores them on Windows |
| `polar2lsl/backends/` | Bluetooth through the USB dongle, or the system's own |
| `polar2lsl/baseline.py`, `logs.py`, `settings.py` | Baseline timer, log files, saved settings |
| `tests/` | Tests with a simulated strap and dongle |
| `tools/`, `build_exe.bat`, `PolarGUI.spec`, `.github/` | Building the Windows app |
| `lsl_api.cfg` | LSL network settings, for running from source |
| `analysis/` | MATLAB scripts and example recordings |

Design notes, known limits and a manual test checklist are in [docs/design.md](docs/design.md).

## Analysis scripts

In [`analysis/`](analysis): `getIBI.m` / `PolarIBI.m` (MATLAB) detect R-peaks and inter-beat
intervals in recorded `.xdf` files; `data.xdf` / `longerdata.xdf` are example recordings. Run them
from inside that folder.
Based on the [MATLAB R-wave detection example](https://nl.mathworks.com/help/wavelet/ug/r-wave-detection-in-the-ecg.html)
and the IBI interpolation by A.R. van Roon (CARSPAN). They need
[xdf-Matlab](https://github.com/xdf-modules/xdf-Matlab) and the Signal Processing Toolbox.

## Credits

Original by M.M. Span (m.m.span@rug.nl), based on code by
[Pareeknikhil](https://towardsdatascience.com/creating-a-data-stream-with-polar-device-a5c93c9ccc59).
USB dongle support uses Google's [Bumble](https://github.com/google/bumble) and
[libwdi](https://github.com/pbatard/libwdi) (LGPL-3.0); built-in Bluetooth uses [bleak](https://github.com/hbldh/bleak). License: GPL-3.0 (see LICENSE).
