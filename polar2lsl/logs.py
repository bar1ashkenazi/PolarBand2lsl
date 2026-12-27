"""Logging to a file (always) and optionally to the console."""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from . import settings

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def day_file(folder: Path) -> Path:
    return folder / f"polar2lsl-{time.strftime('%Y%m%d')}.log"


class _DailyFile(logging.FileHandler):
    """Moves on to a new file when the date changes while the app is open."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        super().__init__(day_file(folder), encoding="utf-8")

    def emit(self, record: logging.LogRecord) -> None:
        name = os.path.abspath(day_file(self.folder))
        if name != self.baseFilename:
            self.close()
            self.baseFilename = name
            try:
                self.stream = self._open()
            except OSError:
                self.handleError(record)
                return
        super().emit(record)


def setup_logging(debug: bool = False, console: bool = False) -> Path | None:
    """One file per day, never deleted. Returns the file, or None if none could be opened."""
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for h in list(root.handlers):
        root.removeHandler(h)
        if isinstance(h, _DailyFile):
            h.close()

    path: Path | None = None
    chosen = settings.log_folder(settings.load())
    for folder in dict.fromkeys((chosen, settings.DEFAULT_LOG_FOLDER)):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = day_file(folder)
            fh = _DailyFile(folder)
        except (OSError, ValueError):
            path = None
            continue
        fh.setLevel(logging.DEBUG if debug else logging.INFO)
        fh.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(fh)
        break

    if console:
        ch = logging.StreamHandler()
        ch.setLevel(logging.DEBUG if debug else logging.INFO)
        ch.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
        root.addHandler(ch)

    set_debug(debug)
    if path is None or path.parent != chosen:
        logging.getLogger("polar2lsl").warning(
            "Cannot use the log folder %s; using %s", chosen, path.parent if path else "none")
    return path


def set_debug(debug: bool) -> None:
    """Diagnostic mode: show Bluetooth library internals too."""
    for h in logging.getLogger().handlers:
        h.setLevel(logging.DEBUG if debug else logging.INFO)
    for noisy in ("bumble", "bleak", "usb1"):
        logging.getLogger(noisy).setLevel(logging.DEBUG if debug else logging.WARNING)
