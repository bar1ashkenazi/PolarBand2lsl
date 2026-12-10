"""Logging to a file (always) and optionally to the console."""
from __future__ import annotations

import logging
import time
from pathlib import Path

LOG_DIR = Path.home() / "Polar2LSL" / "logs"
_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup_logging(debug: bool = False, console: bool = False) -> Path | None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for h in list(root.handlers):
        root.removeHandler(h)

    path: Path | None = None
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = LOG_DIR / f"polar2lsl-{time.strftime('%Y%m%d')}.log"
        fh = logging.FileHandler(path, encoding="utf-8")
        fh.setLevel(logging.DEBUG if debug else logging.INFO)
        fh.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(fh)
    except OSError:
        path = None

    if console:
        ch = logging.StreamHandler()
        ch.setLevel(logging.DEBUG if debug else logging.INFO)
        ch.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
        root.addHandler(ch)

    set_debug(debug)
    return path


def set_debug(debug: bool) -> None:
    """Diagnostic mode: show Bluetooth library internals too."""
    for h in logging.getLogger().handlers:
        h.setLevel(logging.DEBUG if debug else logging.INFO)
    for noisy in ("bumble", "bleak", "usb1"):
        logging.getLogger(noisy).setLevel(logging.DEBUG if debug else logging.WARNING)
