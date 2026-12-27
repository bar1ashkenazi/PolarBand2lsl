"""
Command-line version.

  python Polar2LSL.py --list-adapters
  python Polar2LSL.py --adapter usb:0a12:0001 --scan
  python Polar2LSL.py --adapter usb:0a12:0001 -a C9:09:F1:4C:AA:4D -s MyStream
  python Polar2LSL.py --adapter usb:0a12:0001           (connects to the nearest H10)

Stop with Ctrl+C.
"""
from __future__ import annotations

import argparse
import logging
import sys
import time

from .backends import SYSTEM, list_adapters
from .logs import setup_logging
from .streamer import PolarStreamer, State, default_stream_name, explain, scan_for_straps

log = logging.getLogger("polar2lsl")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="Polar2LSL", description="Stream Polar H10 ECG to LSL.")
    p.add_argument("--list-adapters", action="store_true", help="show Bluetooth adapters and exit")
    p.add_argument("--adapter",
                   help="a USB dongle id like usb:0a12:0001 (default: the dongle that is plugged in), "
                        "or 'system' for the computer's own Bluetooth (never used unless asked for)")
    p.add_argument("--scan", action="store_true", help="look for Polar straps and exit")
    p.add_argument("-a", "--address", help="strap address (from --scan); default: nearest Polar H10")
    p.add_argument("-s", "--stream-name", help="LSL stream name (default: PolarH10_<strap ID>)")
    p.add_argument("--debug", action="store_true", help="diagnostic mode: print every step in detail")
    args = p.parse_args(argv)

    logfile = setup_logging(debug=args.debug, console=True)
    if logfile:
        log.info("Log file: %s", logfile)

    if args.list_adapters:
        for a in list_adapters():
            print(f"  {a.id:24s} {a.label}" + ("" if a.ready else f"\n  {'':24s} NOT READY: {a.note}"))
        return 0

    if not args.adapter:
        ready = [a for a in list_adapters() if a.id != SYSTEM and a.ready]
        if not ready:
            log.error("No USB dongle is ready. Plug one in, and set it up once in the app's window.")
            return 1
        args.adapter = ready[0].id
        log.info("Using %s", ready[0].label)

    if args.scan or not args.address:
        log.info("Scanning for Polar straps with '%s' (8 s)...", args.adapter)
        try:
            found = scan_for_straps(args.adapter)
        except Exception as e:
            log.error("Scan failed: %s", explain(e))
            return 1
        if not found:
            log.error("No Polar strap found. Wear it (moist electrodes) and make sure no phone/app "
                      "is connected to it.")
            return 1
        for d in found:
            print("  " + d.label())
        if args.scan:
            return 0
        h10 = [d for d in found if "h10" in d.name.lower()] or found
        args.address = h10[0].address
        args.stream_name = args.stream_name or default_stream_name(h10[0].name)
        log.info("Using %s", h10[0].label())

    last = {"state": None, "msg": None}

    def on_status(s):
        if (s.state, s.message) != (last["state"], last["msg"]):
            last.update(state=s.state, msg=s.message)
            print(f"[{s.state.value}] {s.message}", flush=True)

    streamer = PolarStreamer(args.adapter, args.address, args.stream_name or "PolarH10", on_status=on_status)
    streamer.start()
    try:
        while streamer.is_running():
            time.sleep(5)
            s = streamer.status
            if s.state == State.STREAMING:
                hr = f"{s.heart_rate} bpm" if s.heart_rate else "-"
                bat = f"{s.battery}%" if s.battery is not None else "-"
                print(f"   {s.samples_per_s:5.1f} samples/s | HR {hr} | battery {bat} | "
                      f"total {s.total_samples} | lost {s.lost_samples} | reconnects {s.reconnects}",
                      flush=True)
    except KeyboardInterrupt:
        print("\nStopping...", flush=True)
        streamer.stop()
        streamer.join(15)
    return 0


if __name__ == "__main__":
    sys.exit(main())
