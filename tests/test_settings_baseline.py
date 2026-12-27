"""Settings file, log folder and the baseline timer's arithmetic."""
from __future__ import annotations

import logging

import pytest

from polar2lsl import baseline, logs, settings
from polar2lsl.streamer import default_stream_name


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(settings, "DEFAULT_LOG_FOLDER", tmp_path / "logs")
    root = logging.getLogger()
    before, level = list(root.handlers), root.level
    yield tmp_path
    for h in list(root.handlers):
        if h not in before:
            root.removeHandler(h)
            h.close()
    for h in before:
        if h not in root.handlers:
            root.addHandler(h)
    root.setLevel(level)


def test_log_folder_is_changed_in_the_file(files):
    settings.save(stream_name="")
    assert logs.setup_logging().parent == files / "logs"
    settings.save(log_folder=str(files / "לוגים"))
    settings.save(stream_name="X")                      # the app saving does not undo it
    assert logs.setup_logging().parent == files / "לוגים"
    (files / "a file").write_text("")
    settings.save(log_folder=str(files / "a file" / "x"))
    assert logs.setup_logging().parent == files / "logs", "unusable folder: fall back"


def test_hand_edited_settings(files):
    settings.SETTINGS.write_text('{"log_folder": "D:\\Lab\\Polar"}', encoding="utf-8-sig")
    assert settings.load()["log_folder"] == "D:\\Lab\\Polar"
    settings.SETTINGS.write_text('{"log_folder": ')
    assert settings.load() == {} and (files / "settings.bad.json").exists()


def test_stream_name():
    assert default_stream_name("Polar H10 ABCD1234") == "PolarH10_ABCD1234"
    assert default_stream_name("") == "PolarH10"


def test_baseline_times(files):
    now = [100.0]
    b = baseline.Baseline(clock=lambda: now[0])

    def frames(until):
        while now[0] < until:
            now[0] += 0.5
            b.on_data(0.5)
    frames(110)
    now[0] = 111
    assert b.times().dropouts == 0                      # a late frame is not a dropout
    now[0] = 115
    assert b.times() == baseline.Times(15, 10, 5, 1)    # counted from the last data
    now[0] = 120.5
    b.on_reconnect()
    b.on_data(0.5)                                      # holds ECG from 120.0 on
    frames(130)
    now[0] = 131
    b.on_reconnect()
    b.on_data(0.5)                                      # quick reconnect still counts
    t = b.finish()
    now[0] = 500
    b.on_data(0.5)
    assert t == b.times() == baseline.Times(31, 20.5, 10.5, 2)
    for _ in range(2):
        path = baseline.save(files / "new", 0, "ABCD1234", "PolarH10_ABCD1234", t)
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    assert len(lines) == 3 and lines[1].endswith("31.0,20.5,10.5,66.1,2")


def test_new_file_at_midnight(files, monkeypatch):
    day = ["20261227"]
    monkeypatch.setattr(logs, "day_file", lambda folder: folder / f"polar2lsl-{day[0]}.log")
    logs.setup_logging()
    log = logging.getLogger("polar2lsl")
    log.info("before")
    day[0] = "20261228"
    log.info("after")
    log.info("later")
    first, second = sorted((files / "logs").iterdir())
    assert "before" in first.read_text() and "after" not in first.read_text()
    assert "after" in second.read_text() and "later" in second.read_text()


def test_logs_menu(files, monkeypatch):
    tk = pytest.importorskip("tkinter")
    from polar2lsl import gui
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    opened, errors = [], []
    monkeypatch.setattr(gui, "open_path", opened.append)
    monkeypatch.setattr(gui.messagebox, "showerror", lambda *a: errors.append(a))
    app = gui.App(root, lambda: [])
    try:
        app.logs_menu.invoke(0)
        app.logs_menu.invoke(1)
        assert opened == [logs.day_file(files / "logs"), files / "logs"] and opened[0].exists()

        def choose(folder):
            monkeypatch.setattr(gui.filedialog, "askdirectory", lambda **k: folder)
            app.logs_menu.invoke(3)
        choose("")                                                  # cancelled
        assert app.log_folder == files / "logs"
        choose(str(files / "new"))
        assert app.log_folder == files / "new" and logs.day_file(files / "new").exists()
        assert settings.load()["log_folder"] == (files / "new").as_posix()
        (files / "a file").write_text("")
        choose(str(files / "a file" / "x"))                         # cannot be used
        assert errors and app.log_folder == files / "new"
        assert settings.load()["log_folder"] == (files / "new").as_posix()
    finally:
        app.closing = True
        root.destroy()
