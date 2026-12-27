"""Baseline timer: how long ECG was arriving, and how long it was not."""
from __future__ import annotations

import csv
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("polar2lsl")
GAP_S = 2.0       # frames come every ~0.56 s; a longer silence counts as disconnected


@dataclass(frozen=True)
class Times:
    total: float
    connected: float
    disconnected: float
    dropouts: int


class Baseline:
    """Start it while ECG is arriving. on_data/on_reconnect come from the Bluetooth thread."""

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self.started_at = time.time()
        self._start = self._last = clock()     # _last: until when ECG is accounted for
        self._end: float | None = None
        self._disconnected = 0.0
        self._dropouts = 0
        self._reconnected = False

    def on_data(self, seconds: float) -> None:
        """A frame arrived that holds this many seconds of ECG."""
        with self._lock:
            if self._end is not None:
                return
            now = self._clock()
            if self._reconnected or now - self._last > GAP_S:
                self._disconnected += max(0.0, now - seconds - self._last)
                self._dropouts += 1
            self._reconnected = False
            self._last = now

    def on_reconnect(self) -> None:
        """The link was made again: the silence before it was a dropout, however short."""
        with self._lock:
            self._reconnected = True

    def finish(self) -> Times:
        with self._lock:
            if self._end is None:
                self._end = self._clock()
        return self.times()

    def times(self) -> Times:
        with self._lock:
            now = self._end if self._end is not None else self._clock()
            off, drops = self._disconnected, self._dropouts
            if self._reconnected or now - self._last > GAP_S:      # disconnected right now
                off += now - self._last
                drops += 1
            total = now - self._start
            return Times(total, total - off, off, drops)


def clock_text(seconds: float) -> str:
    s = int(seconds + 0.5)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


HEADER = ["start", "strap", "stream", "total_s", "connected_s", "disconnected_s",
          "connected_percent", "dropouts"]


def save(folder: Path, started_at: float, strap: str, stream: str, t: Times) -> Path | None:
    """Add one line to baselines.csv. Returns the file, or None if it could not be written."""
    start = time.localtime(started_at)
    row = [time.strftime("%Y-%m-%d %H:%M:%S", start), strap, stream, f"{t.total:.1f}",
           f"{t.connected:.1f}", f"{t.disconnected:.1f}",
           f"{100 * t.connected / t.total if t.total else 0:.1f}", t.dropouts]
    log.info("Baseline: %s", ", ".join(f"{k}={v}" for k, v in zip(HEADER, row)))
    # Excel locks an open file: then this baseline gets a file of its own.
    for name in ("baselines.csv", time.strftime("baseline-%Y%m%d-%H%M%S.csv", start)):
        path = folder / name
        try:
            folder.mkdir(parents=True, exist_ok=True)
            new = not path.exists() or path.stat().st_size == 0
            with path.open("a", newline="", encoding="utf-8-sig" if new else "utf-8") as f:
                csv.writer(f).writerows([HEADER, row] if new else [row])
            return path
        except OSError as e:
            log.warning("Could not write %s: %s", path, e)
    return None
