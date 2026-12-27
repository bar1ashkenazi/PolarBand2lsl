"""
The app's window: three screens, one after the other.

  1. Dongle   detected automatically; one button sets it up if needed
  2. Strap    scan, and choose the ID printed on the strap
  3. Stream   start / stop, live ECG

Only USB dongles are ever used, never the computer's built-in Bluetooth.
All slow work runs in background threads; the window only reads results from a
queue, so it never freezes. Only one thing uses the dongle at a time (self.job).
"""
from __future__ import annotations

import logging
import os
import platform
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import APP_NAME, baseline, dongle_setup, settings
from .backends import UnsupportedDongleError, make_backend
from .dongles import Dongle, DongleState, DongleTracker, list_dongles
from .logs import day_file, setup_logging
from .streamer import (PolarStreamer, State, Status, check_dongle, default_stream_name, explain,
                       scan_for_straps)

log = logging.getLogger("polar2lsl")

GREEN, AMBER, RED, GREY = "#1a7f37", "#9a6700", "#b42318", "#57606a"
WATCH_EVERY_S = 1.0
RECHECK_AFTER_S = 5.0
SCAN_S = 8.0


def strap_id(name: str) -> str:
    """'Polar H10 ABCD1234' -> 'ABCD1234', the ID printed on the strap."""
    return name.split()[-1] if name.split() else name


def open_path(path: Path) -> None:
    """Open a file or folder in the computer's usual program (Notepad, Explorer...)."""
    if sys.platform == "win32":
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])


class App:
    def __init__(self, root: tk.Tk, list_dongles=list_dongles, backend_factory=make_backend,
                 setup=dongle_setup) -> None:
        self.root = root
        self._list_dongles = list_dongles
        self._backend_factory = backend_factory
        self._setup = setup

        self.q: queue.Queue = queue.Queue()
        self.settings = settings.load()
        # Before 2.1's strap-based names every stream was saved as "PolarBand".
        old_default = "log_folder" not in self.settings and self.settings.get("stream_name") == "PolarBand"
        self.custom_name = "" if old_default else str(self.settings.get("stream_name") or "")
        logfile = setup_logging(debug=False)
        self.log_folder = logfile.parent if logfile else settings.log_folder(self.settings)
        log.info("%s started on %s, Python %s", APP_NAME, platform.platform(), platform.python_version())
        self.tracker = DongleTracker(set(self.settings.get("dongles_set_up", [])))
        self.dongle: Dongle | None = None
        self.list_error = ""
        self.seen_list = False
        self.job = ""                          # "", "check", "scan", "setup" or "restore"
        self.checked: str | None = None        # key of the dongle that passed the check
        self.check_error: tuple[str, str, bool] | None = None   # key, message, unsupported
        self.check_time = 0.0
        self.setup_note = ""                   # result of the last setup / restore
        self.keep_restored: str | None = None  # just given back to Windows
        self.straps: list = []
        self.strap = None
        self.scan_note = "Press Scan while wearing the strap."
        self.streamer: PolarStreamer | None = None
        self.stopping = False
        self.baseline: baseline.Baseline | None = None
        self.baseline_text = "Shows how long the strap was connected and disconnected."
        self.busy = ("", 0.0)                  # what the activity bar shows, and since when
        self.closing = False
        self.step = 0

        root.title(f"{APP_NAME} - Polar H10 to LSL")
        root.geometry("620x640")
        root.minsize(560, 600)
        self._build()
        self._save_settings()                  # so the file exists, with log_folder in it
        self.show(0)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        threading.Thread(target=self._watch, daemon=True).start()
        root.after(100, self._poll)

    # -------------------------------------------------------------- settings
    def _save_settings(self) -> None:
        self.settings = settings.save(stream_name=self.custom_name,      # "" = named after the strap
                                      dongles_set_up=sorted(self.tracker.known_models))

    def _keep_typed_name(self) -> None:
        """Remember the stream name only if the user changed it from the strap's own."""
        if self.strap:
            typed = self.name_var.get().strip()
            self.custom_name = "" if typed == default_stream_name(self.strap.name) else typed

    # ---------------------------------------------------------------- layout
    def _build(self) -> None:
        menu = tk.Menu(self.root)
        self.logs_menu = tk.Menu(menu, tearoff=0)
        self.logs_menu.add_command(label="Open today's log", command=self.open_today)
        self.logs_menu.add_command(label="Open logs folder", command=self.open_folder)
        self.logs_menu.add_separator()
        self.logs_menu.add_command(label="Change logs folder...", command=self.change_folder)
        menu.add_cascade(label="Logs", menu=self.logs_menu)
        self.root.config(menu=menu)
        self.steps_lbl = tk.Label(self.root, font=("Segoe UI", 11), fg=GREY, anchor="w")
        self.steps_lbl.pack(fill="x", padx=20, pady=(14, 0))
        ttk.Separator(self.root).pack(fill="x", padx=20, pady=8)
        nav = ttk.Frame(self.root)
        nav.pack(side="bottom", fill="x", padx=20, pady=14)
        self.next_btn = ttk.Button(nav, text="Next", command=lambda: self.show(self.step + 1))
        self.next_btn.pack(side="right")
        self.back_btn = ttk.Button(nav, text="Back", command=lambda: self.show(self.step - 1))
        self.back_btn.pack(side="right", padx=8)
        body = ttk.Frame(self.root)
        body.pack(fill="both", expand=True, padx=20)
        # The large status line, the same place on every screen
        self.head = tk.Label(body, font=("Segoe UI", 17, "bold"), anchor="w", justify="left",
                             wraplength=560)
        self.head.pack(fill="x")
        self.detail = tk.Label(body, font=("Segoe UI", 11), anchor="w", justify="left",
                               wraplength=560, fg="#24292f")
        self.detail.pack(fill="x", pady=(4, 6))
        # Moves whenever the app is working on something. The space is always reserved.
        activity = ttk.Frame(body, height=24)
        activity.pack(fill="x", pady=(0, 8))
        activity.pack_propagate(False)
        self.bar = ttk.Progressbar(activity, mode="indeterminate", length=300)
        self.elapsed = tk.Label(activity, font=("Segoe UI", 10), fg=GREY)
        self.pages = [ttk.Frame(body) for _ in range(3)]

        p = self.pages[0]
        self.setup_btn = ttk.Button(p, text="Set up this dongle", command=self.setup_dongle)
        self.restore_btn = ttk.Button(p, text="Restore dongle", command=self.restore_dongle)

        p = self.pages[1]
        self.scan_btn = ttk.Button(p, text="Scan", command=self.scan)
        self.scan_btn.pack(anchor="w")
        self.strap_frame = ttk.Frame(p)
        self.strap_frame.pack(fill="both", expand=True, pady=12)
        self.strap_var = tk.StringVar()

        p = self.pages[2]
        row = ttk.Frame(p)
        row.pack(fill="x")
        self.start_btn = ttk.Button(row, text="Start streaming", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(row, text="Stop", command=self.stop)
        self.stop_btn.pack(side="left", padx=8)
        self.name_var = tk.StringVar(value=self.custom_name)
        self.name_entry = ttk.Entry(row, textvariable=self.name_var, width=22)
        self.name_entry.pack(side="right")
        ttk.Label(row, text="LSL stream name:").pack(side="right", padx=6)
        self.canvas = tk.Canvas(p, height=170, bg="white", highlightthickness=1,
                                highlightbackground="#d0d7de")
        self.canvas.pack(fill="both", expand=True, pady=12)
        self.numbers = tk.Label(p, font=("Segoe UI", 11), anchor="w", justify="left")
        self.numbers.pack(fill="x")
        row = ttk.Frame(p)
        row.pack(fill="x", pady=(12, 0))
        self.baseline_btn = ttk.Button(row, text="Start baseline", command=self.toggle_baseline)
        self.baseline_btn.pack(side="left", anchor="n")
        self.baseline_lbl = tk.Label(row, font=("Segoe UI", 11), anchor="w", justify="left")
        self.baseline_lbl.pack(side="left", padx=12)

    def show(self, step: int) -> None:
        for p in self.pages:
            p.pack_forget()
        self.step = step
        if step == 1 and not self.straps:
            self.strap = None
        self.pages[step].pack(fill="both", expand=True)
        self.refresh()

    # ------------------------------------------------------- what to display
    def streaming(self) -> bool:
        return self.streamer is not None

    def receiving(self) -> bool:
        s = self.streamer.status if self.streamer else None
        return bool(s and s.state is State.STREAMING and self.streamer.recent_ecg()
                    and s.seconds_since_data is not None)

    def _busy_with(self) -> str:
        """What the app is working on now, or "" when it waits for the user."""
        if self.job == "check" and self.check_error:
            return ""                          # quiet re-check; the screen shows the problem
        if self.job:
            return self.job
        if self.step == 0 and not self.seen_list and not self.list_error:
            return "list"
        if self.streamer:
            if self.stopping:
                return "stop"
            if not self.receiving() and not self.streamer.status.no_dongle:
                return "connect"
        return ""

    def _show_activity(self) -> None:
        what, now = self._busy_with(), time.monotonic()
        if what != self.busy[0]:
            self.busy = (what, now)
            self.bar.stop()
            self.bar.pack_forget()
            self.elapsed.pack_forget()
            if what:
                self.bar.pack(side="left")
                self.elapsed.pack(side="left", padx=10)
                self.bar.config(mode="indeterminate", value=0)
                if what != "scan":
                    self.bar.start(15)
        if not what:
            return
        seconds = now - self.busy[1]
        self.elapsed.config(text=f"{int(seconds)} s")
        if what == "scan":                     # known length: real progress, then keep moving
            if seconds < SCAN_S:
                self.bar.config(mode="determinate", maximum=100, value=100 * seconds / SCAN_S)
            elif str(self.bar["mode"]) == "determinate":
                self.bar.config(mode="indeterminate", value=0)
                self.bar.start(15)

    def dongle_ready(self) -> bool:
        return bool(self.dongle and self.dongle.state is DongleState.READY
                    and self.dongle.key == self.checked)

    def _dongle_text(self) -> tuple[str, str, str, str]:
        """(headline, explanation, colour, setup button text or '')"""
        d = self.dongle
        if self.job == "setup":
            return ("Setting up the dongle...", "Windows asks for administrator approval: choose "
                    "Yes. This can take a minute or two. Leave the dongle plugged in.", AMBER, "")
        if self.job == "restore":
            return ("Restoring the dongle...", "Windows asks for administrator approval: "
                    "choose Yes.", AMBER, "")
        if self.list_error:
            return "Cannot look for dongles", self.list_error, RED, ""
        if not self.seen_list:
            return "Looking for a dongle...", "", GREY, ""
        if d is None:
            if self.tracker.unconfirmed:
                return ("Unplug the dongle and plug it back in",
                        "This shows the app which Bluetooth device is the dongle and which is the "
                        "computer's own. If no dongle is plugged in yet, plug it in now.", AMBER, "")
            return ("Plug in the Bluetooth dongle", "It is detected automatically.", AMBER, "")
        if not d.supported:
            return ("Dongle not supported", f"{d.label()} does not work with this app. "
                    "Plug in a different dongle.", RED, "")
        if d.state is DongleState.NEEDS_SETUP:
            if not self._setup.can_install():
                return ("Dongle needs setup", "This copy of the app was built without the setup "
                        "tool. Download the official version.", RED, "")
            if self.keep_restored == d.key:
                return ("Dongle restored", "It works as a normal Bluetooth dongle again. You can "
                        "unplug it, or set it up again to use it here.", GREEN, "Set up this dongle")
            text = ("Windows has undone this dongle's setup. Press the button to repair it."
                    if d.model in self.tracker.known_models else
                    "Needed once for a new dongle. Windows will ask for administrator approval.")
            note = f"\n\n{self.setup_note}" if self.setup_note else ""
            return "Dongle needs setup", f"{d.label()}\n{text}{note}", AMBER, "Set up this dongle"
        if self.dongle_ready():
            return "Dongle ready", f"{d.label()}\nPress Next.", GREEN, ""
        if self.check_error and self.check_error[0] == d.key:
            _, msg, unsupported = self.check_error
            if unsupported:
                return "Dongle not supported", f"{msg} Plug in a different dongle.", RED, ""
            again = "Set up again" if self._setup.can_install() else ""
            return "The dongle does not respond", f"{msg}\n\n{self.setup_note}".strip(), RED, again
        return "Checking the dongle...", d.label(), GREY, ""

    def _stream_text(self) -> tuple[str, str, str]:
        sid = strap_id(self.strap.name) if self.strap else ""
        if not self.streamer:
            return ("Ready to stream", f"Strap {sid}. Press Start streaming. To change the dongle "
                    "or the strap, press Back.", GREY)
        if self.stopping:
            return "Stopping...", "", GREY
        s = self.streamer.status
        if self.receiving():
            return (f"Receiving from strap {sid} through USB dongle",
                    f"LSL stream '{self.streamer.stream_name}' is live. Record it with LabRecorder.",
                    GREEN)
        if s.no_dongle:
            return ("Plug the dongle back in", "Streaming continues by itself with the same "
                    "dongle. To use a different dongle, press Stop and then Back.", RED)
        if s.state is State.RECONNECTING:
            return "Connection lost - reconnecting...", s.message, RED
        return f"Connecting to strap {sid}...", s.message, AMBER

    def refresh(self) -> None:
        """Make every widget match the current situation. Safe to call any time."""
        names = ("1  Dongle", "2  Strap", "3  Stream")
        self.steps_lbl.config(text="      ".join(
            f"[ {n} ]" if i == self.step else n for i, n in enumerate(names)))
        idle = not self.job
        ready = self.dongle_ready()
        button = ""
        if self.step == 0:
            head, detail, colour, button = self._dongle_text()
        elif self.step == 1:
            if not ready and self.job == "check" and not self.check_error:
                head, detail, colour = "Checking the dongle...", "", GREY
            elif not ready:
                head, detail, colour = ("The dongle is not available",
                                        "Press Back to see what is wrong.", RED)
            elif self.job == "scan":
                head, detail, colour = "Looking for straps...", "This takes about 8 seconds.", AMBER
            elif self.straps:
                head, detail, colour = ("Which strap?", "Choose the ID that is printed on the "
                                        "strap, then press Next.", GREEN if self.strap else AMBER)
            else:
                head, detail, colour = "Find the strap", self.scan_note, AMBER
        else:
            head, detail, colour = self._stream_text()
            if not self.streamer and not ready:
                head, detail, colour = (
                    ("Checking the dongle...", "", GREY) if self.job == "check" else
                    ("The dongle is not available", "Press Back twice to see what is wrong.", RED))
        self.head.config(text=head, fg=colour)
        self.detail.config(text=detail)
        self._show_activity()

        self._visible(self.setup_btn, bool(button))
        self.setup_btn.config(text=button or "Set up this dongle", state=_on(idle))
        d = self.dongle
        self._visible(self.restore_btn, self.step == 0 and bool(
            d and d.state is DongleState.READY and d.inf_provider.lower() == "libwdi"))
        self.restore_btn.config(state=_on(idle))
        self.scan_btn.config(state=_on(idle and ready),
                             text="Scan again" if self.straps else "Scan")
        for w in self.strap_frame.winfo_children():
            w.config(state=_on(idle))

        streaming = self.streaming()
        # While streaming there is no way back: Stop first.
        self.back_btn.config(state=_on(self.step > 0 and idle and not streaming))
        can_next = (self.step == 0 and ready) or (self.step == 1 and ready and self.strap)
        self.next_btn.config(state=_on(bool(can_next) and idle))
        self.start_btn.config(state=_on(not streaming and idle and ready))
        self.stop_btn.config(state=_on(streaming and not self.stopping))
        self.baseline_btn.config(text="Stop baseline" if self.baseline else "Start baseline",
                                 state=_on(self.baseline or (self.receiving() and not self.stopping)))
        self.baseline_lbl.config(text=self._baseline_line(self.baseline.times())
                                 if self.baseline else self.baseline_text)
        self.name_entry.config(state=_on(not streaming))
        if self.step == 2:
            self._draw()

    @staticmethod
    def _visible(widget, visible: bool) -> None:
        if visible and not widget.winfo_manager():
            widget.pack(anchor="w", pady=(0, 10))
        elif not visible and widget.winfo_manager():
            widget.pack_forget()

    def _draw(self) -> None:
        c = self.canvas
        c.delete("all")
        s = self.streamer.status if self.streamer else Status()
        live = s.state is State.STREAMING
        data = self.streamer.recent_ecg() if self.streamer else []
        if len(data) > 1:
            w, h = c.winfo_width(), c.winfo_height()
            lo, hi = min(data), max(data)
            span = max(hi - lo, 200)            # microvolts; do not blow up pure noise
            mid = (hi + lo) / 2
            pts = []
            for i, v in enumerate(data):
                pts += [w * i / (len(data) - 1), h / 2 - (v - mid) / span * (h - 20)]
            c.create_line(*pts, fill=GREEN if live else "#afb8c1", width=1.5)
        hr = f"{s.heart_rate} bpm" if live and s.heart_rate else "-"
        bat = f"{s.battery}%" if s.battery is not None else "-"
        rate = f"{s.samples_per_s:.0f}" if live else "0"
        self.numbers.config(text=f"HR: {hr}   Battery: {bat}   Samples/s: {rate}   "
                       f"Reconnects: {s.reconnects}   Lost samples: {s.lost_samples}")

    # ------------------------------------------------------- background work
    def _watch(self) -> None:
        """Notices dongles being plugged in and out. Never opens a dongle."""
        while not self.closing:
            try:
                self.q.put(("dongles", self._list_dongles()))
            except Exception as e:
                log.debug("listing dongles failed", exc_info=True)
                self.q.put(("list_error", explain(e)))
            time.sleep(WATCH_EVERY_S)

    def _run(self, job: str, work) -> None:
        """Run work() in the background; its result arrives in _done()."""
        self.job = job

        def target():
            try:
                result, error = work(), None
            except Exception as e:
                log.debug("%s failed", job, exc_info=True)
                result, error = None, e
            self.q.put(("done", (job, result, error)))

        threading.Thread(target=target, daemon=True).start()
        self.refresh()

    def _poll(self) -> None:
        try:
            while True:
                kind, value = self.q.get_nowait()
                if kind == "dongles":
                    self._on_dongles(value)
                elif kind == "list_error":
                    if value != self.list_error:
                        log.error("Cannot list dongles: %s", value)
                    self.list_error = value
                else:
                    self._done(*value)
        except queue.Empty:
            pass
        if self.streamer and not self.streamer.is_running():
            self._finish_baseline()
            self.streamer, self.stopping = None, False
        if self.closing and not self.streamer:
            self.root.destroy()
            return
        self._maybe_check()
        self.refresh()
        self.root.after(100, self._poll)

    def _on_dongles(self, present: list[Dongle]) -> None:
        self.list_error, self.seen_list = "", True
        before, unconfirmed = self.dongle, list(self.tracker.unconfirmed)
        self.dongle = self.tracker.update(present)
        if self.tracker.unconfirmed != unconfirmed:
            log.info("Not confirmed as a dongle: %s", self.tracker.unconfirmed or "none")
        # Unplugged and plugged back in: check it again (but not under a running stream).
        keys = {d.key for d in present if d.state is DongleState.READY}
        if self.checked not in keys:
            self.checked = None
        if self.check_error and self.check_error[0] not in keys:
            self.check_error = None
        if self.keep_restored not in {d.key for d in present}:
            self.keep_restored = None
        if self.dongle != before:
            if not before or not self.dongle or before.key != self.dongle.key:
                self.setup_note = ""
            log.info("Dongle: %s", self.dongle or "none")

    def _maybe_check(self) -> None:
        """Really open a dongle once before calling it ready."""
        d = self.dongle
        if (self.job or self.streamer or self.closing or d is None or not d.supported
                or d.state is not DongleState.READY or self.dongle_ready()):
            return
        if self.check_error and (self.check_error[2]
                                 or time.monotonic() - self.check_time < RECHECK_AFTER_S):
            return
        self._run("check", lambda: (check_dongle(d.adapter_id, self._backend_factory(d.adapter_id)), d)[1])
        self.checking = d

    def _done(self, job: str, result, error: Exception | None) -> None:
        self.job = ""
        if job == "check":
            d = self.checking
            self.check_time = time.monotonic()
            if error is None:
                self.checked, self.check_error, self.setup_note = d.key, None, ""
                log.info("Dongle ready: %s", d.label())
            else:
                self.check_error = (d.key, explain(error), isinstance(error, UnsupportedDongleError))
                log.warning("Dongle check failed: %s", explain(error))
        elif job == "scan":
            self._show_straps(result, error)
        elif job == "setup":
            self.check_error = None
            if error is None:
                self.tracker.known_models.add(result.model)
                self._save_settings()
                self.setup_note = ("Setup finished. If this message stays for more than 10 seconds, "
                                   "unplug the dongle and plug it back in.")
            else:
                self.setup_note = str(error)
                log.error("Dongle setup failed: %s", error)
        elif job == "restore":
            if error is None:
                self.tracker.known_models.discard(result.model)
                self.keep_restored = result.key
                self._save_settings()
            else:
                log.error("Dongle restore failed: %s", error)
                messagebox.showerror("Restore dongle", str(error))

    # --------------------------------------------------------------- buttons
    def setup_dongle(self) -> None:
        d = self.dongle
        if not d or self.job:
            return
        if not messagebox.askokcancel(
                "Set up this dongle", f"{d.label()}\n\nIs this the USB dongle you plugged in? After "
                "setup it works only with this app, until you press Restore dongle."):
            return
        self.setup_note, self.keep_restored, self.checked = "", None, None
        self._run("setup", lambda: self._change(self._setup.install, d))

    def restore_dongle(self) -> None:
        d = self.dongle
        if not d or self.job or not messagebox.askokcancel(
                "Restore dongle", f"{d.label()}\n\nMake it a normal Bluetooth dongle again? "
                "To use it here later, it needs the setup again."):
            return
        self.checked = None
        self._run("restore", lambda: self._change(self._setup.restore, d))

    def _change(self, action, d: Dongle) -> Dongle:
        action(d)
        # Look again before reporting back, so the window never shows the old state.
        self.q.put(("dongles", self._list_dongles()))
        return d

    def scan(self) -> None:
        if self.job or not self.dongle_ready():
            return
        self._keep_typed_name()
        d, self.straps, self.strap = self.dongle, [], None
        self._clear_straps()
        self._run("scan", lambda: scan_for_straps(d.adapter_id,
                                                  backend=self._backend_factory(d.adapter_id)))

    def _clear_straps(self) -> None:
        self.strap_var.set("")
        for w in self.strap_frame.winfo_children():
            w.destroy()

    def _show_straps(self, found, error) -> None:
        self._clear_straps()
        self.straps = found or []
        if error is not None:
            self.scan_note = f"The scan failed: {explain(error)} Press Scan to try again."
            log.error("Scan failed: %s", explain(error))
        elif not found:
            self.scan_note = ("No strap found. Wear it with moist electrodes, close it in any "
                              "phone app, and press Scan again.")
        log.info("Straps found: %s", ", ".join(s.label() for s in self.straps) or "none")
        for s in self.straps:
            signal = f"   (signal {s.rssi} dBm)" if s.rssi is not None else ""
            ttk.Radiobutton(self.strap_frame, text=f"{strap_id(s.name)}   {s.name}{signal}",
                            value=s.address, variable=self.strap_var,
                            command=self._choose_strap).pack(anchor="w", pady=3)

    def _choose_strap(self) -> None:
        self._keep_typed_name()
        self.strap = next((s for s in self.straps if s.address == self.strap_var.get()), None)
        if self.strap:
            self.name_var.set(self.custom_name or default_stream_name(self.strap.name))
        self.refresh()

    def start(self) -> None:
        if self.streamer or self.job or not self.dongle_ready() or not self.strap:
            return
        self._keep_typed_name()
        self._save_settings()
        name = self.custom_name or default_stream_name(self.strap.name)
        self.name_var.set(name)
        self.streamer = PolarStreamer(self.dongle.adapter_id, self.strap.address,
                                      name, backend_factory=self._backend_factory)
        self.streamer.start()
        self.refresh()

    def stop(self) -> None:
        if self.streamer:
            self._finish_baseline()
            self.stopping = True
            self.streamer.stop()
            self.refresh()

    # ------------------------------------------------------------- Logs menu
    def open_today(self) -> None:
        log.info("Log opened from the menu.")      # also makes sure today's file exists
        self._open(day_file(self.log_folder))

    def open_folder(self) -> None:
        self._open(self.log_folder)

    def _open(self, path: Path) -> None:
        try:
            open_path(path)
        except OSError as e:
            log.warning("Could not open %s: %s", path, e)
            messagebox.showerror("Logs", f"Could not open {path}\n\n{e}")

    def change_folder(self) -> None:
        chosen = filedialog.askdirectory(parent=self.root, title="Folder for new logs",
                                         initialdir=str(self.log_folder))
        if not chosen or Path(chosen) == self.log_folder:
            return
        before = self.log_folder
        settings.save(log_folder=Path(chosen).as_posix())
        logfile = setup_logging(debug=False)
        if logfile is None or logfile.parent != Path(chosen):
            settings.save(log_folder=before.as_posix())
            setup_logging(debug=False)
            messagebox.showerror("Logs", f"The app cannot write in {chosen}\n\nLogs stay in {before}")
            return
        self.log_folder = logfile.parent
        log.info("Logs folder changed from %s to %s", before, self.log_folder)

    # -------------------------------------------------------------- baseline
    def toggle_baseline(self) -> None:
        if self.baseline:
            self._finish_baseline()
        elif self.receiving():
            self.baseline = self.streamer.baseline = baseline.Baseline()
            log.info("Baseline started.")
        self.refresh()

    def _finish_baseline(self) -> None:
        """Also called when streaming ends, so a baseline is never lost."""
        if not self.baseline:
            return
        b, self.baseline = self.baseline, None
        self.streamer.baseline = None
        t = b.finish()
        path = baseline.save(self.log_folder, b.started_at, strap_id(self.strap.name),
                             self.streamer.stream_name, t)
        self.baseline_text = (f"{self._baseline_line(t)}\n"
                              + (f"Finished. Saved in {path.name}" if path else
                                 "Finished, but it could not be saved. Write these numbers down."))

    @staticmethod
    def _baseline_line(t: baseline.Times) -> str:
        c = baseline.clock_text
        total, connected = int(t.total + 0.5), int(t.connected + 0.5)     # so the parts add up
        return (f"Total {c(total)}     Dropouts {t.dropouts}\n"
                f"Connected {c(connected)}     Disconnected {c(total - connected)}")

    def on_close(self) -> None:
        self.closing = True
        if self.streamer:
            self.stop()
            self.root.after(8000, self.root.destroy)   # never hang on exit


def _on(condition) -> str:
    return "normal" if condition else "disabled"


def main() -> None:
    root = tk.Tk()
    try:
        icon = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "icon.ico"
        if sys.platform == "win32" and icon.exists():
            root.iconbitmap(str(icon))
    except Exception:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
