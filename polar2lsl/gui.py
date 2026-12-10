"""
Windows-friendly GUI (tkinter, ships with Python).

All Bluetooth work happens in background threads; this window only reads
results from queues, so it never freezes.
"""
from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from . import dongle_setup
from .backends import SYSTEM, AdapterChoice, list_adapters
from .logs import LOG_DIR, set_debug, setup_logging
from .streamer import PolarStreamer, State, Status, explain, scan_for_straps

log = logging.getLogger("polar2lsl")
SETTINGS = Path.home() / "Polar2LSL" / "settings.json"

STATE_COLORS = {
    State.IDLE: "#666666",
    State.CONNECTING: "#b8860b",
    State.STREAMING: "#1a7f37",
    State.RECONNECTING: "#c0392b",
    State.STOPPING: "#666666",
    State.STOPPED: "#666666",
}


class QueueHandler(logging.Handler):
    def __init__(self, q: queue.Queue) -> None:
        super().__init__()
        self.q = q
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        self.q.put(("log", self.format(record)))


class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self.streamer: PolarStreamer | None = None
        self.adapters: list[AdapterChoice] = []
        self.straps: dict[str, str] = {}   # label -> address
        self.closing = False

        self.logfile = setup_logging(debug=False)
        handler = QueueHandler(self.q)
        handler.setLevel(logging.INFO)
        self.log_handler = handler
        logging.getLogger().addHandler(handler)

        root.title("Polar H10 → LSL")
        root.minsize(560, 520)
        self._build()
        self._load_settings()
        self.refresh_adapters()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(150, self._poll)

    # ---------------------------------------------------------------- layout
    def _build(self) -> None:
        pad = dict(padx=6, pady=4)
        f = ttk.Frame(self.root, padding=8)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)

        ttk.Label(f, text="Bluetooth adapter:").grid(row=0, column=0, sticky="w", **pad)
        self.adapter_var = tk.StringVar()
        self.adapter_box = ttk.Combobox(f, textvariable=self.adapter_var, state="readonly")
        self.adapter_box.grid(row=0, column=1, sticky="ew", **pad)
        self.adapter_box.bind("<<ComboboxSelected>>", lambda e: self._adapter_changed())
        self.refresh_btn = ttk.Button(f, text="Refresh", command=self.refresh_adapters)
        self.refresh_btn.grid(row=0, column=2, **pad)
        self.adapter_note = ttk.Label(f, text="", foreground="#c0392b", wraplength=520)
        self.adapter_note.grid(row=1, column=0, columnspan=2, sticky="w", padx=6)
        self.setup_btn = ttk.Button(f, text="Set up dongle...", command=self.dongle_wizard)
        self.setup_btn.grid(row=1, column=2, **pad)
        self.setup_btn.grid_remove()

        ttk.Label(f, text="Strap:").grid(row=2, column=0, sticky="w", **pad)
        self.strap_var = tk.StringVar()
        self.strap_box = ttk.Combobox(f, textvariable=self.strap_var)
        self.strap_box.grid(row=2, column=1, sticky="ew", **pad)
        self.scan_btn = ttk.Button(f, text="Scan", command=self.scan)
        self.scan_btn.grid(row=2, column=2, **pad)

        ttk.Label(f, text="LSL stream name:").grid(row=3, column=0, sticky="w", **pad)
        self.name_var = tk.StringVar(value="PolarBand")
        self.name_entry = ttk.Entry(f, textvariable=self.name_var)
        self.name_entry.grid(row=3, column=1, sticky="ew", **pad)

        bar = ttk.Frame(f)
        bar.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(6, 2))
        self.start_btn = ttk.Button(bar, text="Start streaming", command=self.start)
        self.start_btn.pack(side="left", padx=6)
        self.stop_btn = ttk.Button(bar, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        self.debug_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Diagnostic mode", variable=self.debug_var,
                        command=self._debug_changed).pack(side="left", padx=12)
        ttk.Button(bar, text="Open log folder", command=self.open_logs).pack(side="right", padx=6)

        st = ttk.LabelFrame(f, text="Status", padding=8)
        st.grid(row=5, column=0, columnspan=3, sticky="ew", **pad)
        st.columnconfigure(1, weight=1)
        self.state_lbl = tk.Label(st, text=State.IDLE.value, font=("Segoe UI", 14, "bold"),
                                  fg=STATE_COLORS[State.IDLE], anchor="w")
        self.state_lbl.grid(row=0, column=0, columnspan=4, sticky="w")
        self.msg_lbl = ttk.Label(st, text="Choose an adapter and a strap, then press Start.",
                                 wraplength=520)
        self.msg_lbl.grid(row=1, column=0, columnspan=4, sticky="w", pady=(0, 6))
        self.fields = {}
        for i, (key, title) in enumerate([("hr", "Heart rate"), ("bat", "Battery"),
                                          ("rate", "Samples/s"), ("age", "Last data"),
                                          ("total", "Samples sent"), ("rec", "Reconnects")]):
            ttk.Label(st, text=title + ":").grid(row=2 + i // 2, column=(i % 2) * 2, sticky="w")
            v = ttk.Label(st, text="-", width=14)
            v.grid(row=2 + i // 2, column=(i % 2) * 2 + 1, sticky="w")
            self.fields[key] = v

        self.log_box = ScrolledText(f, height=10, state="disabled", wrap="word",
                                    font=("Consolas", 9))
        self.log_box.grid(row=6, column=0, columnspan=3, sticky="nsew", **pad)
        f.rowconfigure(6, weight=1)

    # -------------------------------------------------------------- settings
    def _load_settings(self) -> None:
        try:
            s = json.loads(SETTINGS.read_text())
        except Exception:
            return
        self._saved_adapter = s.get("adapter")
        if s.get("address"):
            self.strap_var.set(s.get("strap_label") or s["address"])
            self.straps[self.strap_var.get()] = s["address"]
        if s.get("stream_name"):
            self.name_var.set(s["stream_name"])

    def _save_settings(self, adapter_id: str, address: str) -> None:
        try:
            SETTINGS.parent.mkdir(parents=True, exist_ok=True)
            SETTINGS.write_text(json.dumps({
                "adapter": adapter_id, "address": address,
                "strap_label": self.strap_var.get(), "stream_name": self.name_var.get()}))
        except OSError:
            pass

    # -------------------------------------------------------------- adapters
    def refresh_adapters(self) -> None:
        self.refresh_btn.config(state="disabled")

        def work():
            try:
                self.q.put(("adapters", list_adapters()))
            except Exception as e:
                log.error("Could not list adapters: %s", explain(e))
                self.q.put(("adapters", [AdapterChoice(SYSTEM, "Computer's built-in Bluetooth")]))

        threading.Thread(target=work, daemon=True).start()

    def _show_adapters(self, adapters: list[AdapterChoice]) -> None:
        current = self._selected_adapter()
        self.adapters = adapters
        self.adapter_box["values"] = [a.display() for a in adapters]
        wanted = (current.id if current else None) or getattr(self, "_saved_adapter", None)
        idx = next((i for i, a in enumerate(adapters) if a.id == wanted), None)
        if idx is None:   # prefer a ready USB dongle, then one still needing setup, else system
            idx = next((i for i, a in enumerate(adapters) if a.id != SYSTEM and a.ready),
                       next((i for i, a in enumerate(adapters) if a.id != SYSTEM), 0))
        self.adapter_box.current(idx)
        self._adapter_changed()
        self.refresh_btn.config(state="normal")
        dongles = [a for a in adapters if a.id != SYSTEM]
        log.info("Found %d USB Bluetooth dongle(s).", len(dongles))
        callback, self._after_refresh = getattr(self, "_after_refresh", None), None
        if callback:
            callback()
        elif not getattr(self, "_wizard_offered", False) and self._needs_driver(
                self._selected_adapter()):
            self._wizard_offered = True   # first start on this computer: offer setup once
            self.root.after(300, self.dongle_wizard)

    def _selected_adapter(self) -> AdapterChoice | None:
        i = self.adapter_box.current()
        return self.adapters[i] if 0 <= i < len(self.adapters) else None

    def _adapter_changed(self) -> None:
        a = self._selected_adapter()
        self.adapter_note.config(text=(a.note if a and not a.ready else ""))
        if self._needs_driver(a):
            self.setup_btn.grid()
        else:
            self.setup_btn.grid_remove()

    # ---------------------------------------------------------- dongle setup
    @staticmethod
    def _needs_driver(a: AdapterChoice | None) -> bool:
        return bool(a and a.id.startswith("usb:") and not a.ready
                    and dongle_setup.is_windows() and ("Zadig" in a.note or "dongle setup" in a.note))

    def dongle_wizard(self) -> None:
        a = self._selected_adapter()
        if not self._needs_driver(a):
            return
        if getattr(self, "_wizard", None) and self._wizard.winfo_exists():
            self._wizard.lift()
            return
        vid, pid = dongle_setup.parse_spec(a.id)
        w = tk.Toplevel(self.root)
        self._wizard = w
        w.title("One-time dongle setup")
        w.transient(self.root)
        body = ttk.Frame(w, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"Set up: {a.label}", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(body, text=dongle_setup.steps_text(vid, pid), justify="left").pack(
            anchor="w", pady=(6, 8))
        result = ttk.Label(body, text="", foreground="#c0392b", wraplength=560)
        bar = ttk.Frame(body)
        bar.pack(fill="x")

        def open_zadig():
            try:
                folder = dongle_setup.prepare(vid, pid, a.label)
                dongle_setup.launch(folder)
                result.config(text=f"Zadig is open. The preset file is in {folder}",
                              foreground="#1a7f37")
            except Exception as e:
                log.error("Dongle setup: %s", e)
                result.config(text=str(e), foreground="#c0392b")

        def copy_it():
            self.root.clipboard_clear()
            self.root.clipboard_append(dongle_setup.it_instructions(vid, pid))
            result.config(text="Instructions copied - paste them into an email to IT.",
                          foreground="#1a7f37")

        def check_again():
            result.config(text="Checking...", foreground="#666666")
            self._after_refresh = lambda: self._wizard_check(w, a.id, result)
            self.refresh_adapters()

        ttk.Button(bar, text="Open Zadig", command=open_zadig).pack(side="left", padx=4)
        ttk.Button(bar, text="Check again", command=check_again).pack(side="left", padx=4)
        ttk.Button(bar, text="Copy instructions", command=copy_it).pack(side="left", padx=4)
        ttk.Button(bar, text="Close", command=w.destroy).pack(side="right", padx=4)
        result.pack(anchor="w", pady=(8, 0))

    def _wizard_check(self, w: tk.Toplevel, adapter_id: str, result: ttk.Label) -> None:
        a = next((x for x in self.adapters if x.id == adapter_id), None)
        if not w.winfo_exists():
            return
        if a is None:
            result.config(text="The dongle is not plugged in.", foreground="#c0392b")
        elif a.ready:
            log.info("Dongle setup done: %s is ready.", a.label)
            messagebox.showinfo("Dongle ready", "The dongle is ready. You can Scan and Start now.",
                                parent=w)
            w.destroy()
        else:
            result.config(text="Not ready yet: " + a.note, foreground="#c0392b")

    # ------------------------------------------------------------------ scan
    def scan(self) -> None:
        a = self._selected_adapter()
        if not a:
            return
        self.scan_btn.config(state="disabled", text="Scanning...")
        log.info("Scanning for Polar straps (8 s)...")

        def work():
            try:
                self.q.put(("scan", scan_for_straps(a.id)))
            except Exception as e:
                log.error("Scan failed: %s", explain(e))
                self.q.put(("scan", None))

        threading.Thread(target=work, daemon=True).start()

    def _show_scan(self, found) -> None:
        self.scan_btn.config(state="normal", text="Scan")
        if found is None:
            return
        if not found:
            log.info("No Polar strap found. Wear it (moist electrodes) and disconnect it from "
                     "phones/other apps.")
            return
        self.straps = {d.label(): d.address for d in found}
        self.strap_box["values"] = list(self.straps)
        h10 = [d for d in found if "h10" in d.name.lower()] or found
        self.strap_var.set(h10[0].label())
        log.info("Found: %s", ", ".join(self.straps))

    # ---------------------------------------------------------- start / stop
    def start(self) -> None:
        a = self._selected_adapter()
        text = self.strap_var.get().strip()
        address = self.straps.get(text, text)
        if not a:
            messagebox.showwarning("Polar2LSL", "Choose a Bluetooth adapter first.")
            return
        if not address:
            messagebox.showwarning("Polar2LSL", "Press Scan to find the strap first.")
            return
        if not a.ready:
            messagebox.showwarning("Polar2LSL", a.note or "This adapter is not ready.")
            return
        name = self.name_var.get().strip() or "PolarBand"
        self._save_settings(a.id, address)
        self.streamer = PolarStreamer(a.id, address, name,
                                      on_status=lambda s: self.q.put(("status", s)))
        self.streamer.start()
        self._set_running(True)

    def stop(self) -> None:
        if self.streamer:
            self.stop_btn.config(state="disabled")
            self.state_lbl.config(text=State.STOPPING.value, fg=STATE_COLORS[State.STOPPING])
            self.streamer.stop()

    def _set_running(self, running: bool) -> None:
        normal = "disabled" if running else "normal"
        for w in (self.start_btn, self.scan_btn, self.refresh_btn, self.name_entry):
            w.config(state=normal)
        self.adapter_box.config(state="disabled" if running else "readonly")
        self.strap_box.config(state="disabled" if running else "normal")
        self.stop_btn.config(state="normal" if running else "disabled")

    def _show_status(self, s: Status) -> None:
        self.state_lbl.config(text=s.state.value, fg=STATE_COLORS.get(s.state, "#666"))
        self.msg_lbl.config(text=s.message)
        self.fields["hr"].config(text=f"{s.heart_rate} bpm" if s.heart_rate else "-")
        self.fields["bat"].config(text=f"{s.battery}%" if s.battery is not None else "-")
        self.fields["rate"].config(text=f"{s.samples_per_s:.0f}")
        self.fields["age"].config(text=(f"{s.seconds_since_data:.1f} s ago"
                                        if s.seconds_since_data is not None else "-"))
        lost = f" ({s.lost_samples} lost)" if s.lost_samples else ""
        self.fields["total"].config(text=f"{s.total_samples}{lost}")
        self.fields["rec"].config(text=str(s.reconnects))

    # ------------------------------------------------------------------ misc
    def _debug_changed(self) -> None:
        set_debug(self.debug_var.get())
        self.log_handler.setLevel(logging.DEBUG if self.debug_var.get() else logging.INFO)
        log.info("Diagnostic mode %s.", "on" if self.debug_var.get() else "off")

    def open_logs(self) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(LOG_DIR)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(LOG_DIR)])
        else:
            subprocess.Popen(["xdg-open", str(LOG_DIR)])

    def _append_log(self, line: str) -> None:
        self.log_box.config(state="normal")
        self.log_box.insert("end", line + "\n")
        if int(self.log_box.index("end-1c").split(".")[0]) > 2000:
            self.log_box.delete("1.0", "500.0")
        self.log_box.see("end")
        self.log_box.config(state="disabled")

    def _poll(self) -> None:
        latest_status = None
        try:
            for _ in range(500):
                kind, value = self.q.get_nowait()
                if kind == "log":
                    self._append_log(value)
                elif kind == "status":
                    latest_status = value
                elif kind == "adapters":
                    self._show_adapters(value)
                elif kind == "scan":
                    self._show_scan(value)
        except queue.Empty:
            pass
        if latest_status is not None:
            self._show_status(latest_status)
        if self.streamer and not self.streamer.is_running():
            self._set_running(False)
            self.streamer = None
            if self.closing:
                self.root.destroy()
                return
        self.root.after(150, self._poll)

    def on_close(self) -> None:
        if self.streamer and self.streamer.is_running():
            self.closing = True
            self.stop()
            self.root.after(8000, self.root.destroy)   # never hang on exit
        else:
            self.root.destroy()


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
