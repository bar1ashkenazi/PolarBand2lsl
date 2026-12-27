"""The settings file."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

log = logging.getLogger("polar2lsl")
SETTINGS = Path.home() / "Polar2LSL" / "settings.json"
DEFAULT_LOG_FOLDER = Path.home() / "Polar2LSL" / "logs"


def load() -> dict:
    try:
        text = SETTINGS.read_text(encoding="utf-8-sig")     # Notepad may add a BOM
    except (OSError, UnicodeError):
        return {}
    for attempt in (text, text.replace("\\", "\\\\")):      # D:\Data typed with single backslashes
        try:
            s = json.loads(attempt)
            return s if isinstance(s, dict) else {}
        except ValueError:
            pass
    try:        # keep a file with a typing mistake, so nothing in it is lost
        os.replace(SETTINGS, SETTINGS.with_suffix(".bad.json"))
    except OSError:
        pass
    return {}


def save(**changes) -> dict:
    """Change only these settings; keeps edits made in the file while the app was open."""
    s = load()
    s.setdefault("log_folder", DEFAULT_LOG_FOLDER.as_posix())
    s.update(changes)
    try:
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        log.warning("Could not save settings: %s", e)
    return s


def log_folder(s: dict) -> Path:
    value = s.get("log_folder")
    if not isinstance(value, str) or not value.strip():
        return DEFAULT_LOG_FOLDER
    return Path(os.path.expandvars(value.strip())).expanduser()
