"""Dongle detection, setup and the three-screen window, all simulated."""
from __future__ import annotations

import sys
import time
from dataclasses import replace

import pytest

from polar2lsl import dongle_setup as ds
from polar2lsl.dongles import Dongle, DongleState, DongleTracker, dongle_from_registry
from tests.fake_h10 import H10_ADDRESS, SimWorld

BT = [r"USB\Class_E0&SubClass_01&Prot_01", r"USB\Class_E0"]
PATH = r"USB\VID_2C4E&PID_0115\00E04C239987"
EXTERNAL = "{7d5c1bd2-0000-11ee-9c3b-806e6f6e6963}"
NEW = Dongle("USB\\A", 0x2C4E, 0x0115, DongleState.NEEDS_SETUP, "Mercusys USB dongle")
READY = replace(NEW, state=DongleState.READY, service="WINUSB", inf="oem42.inf",
                inf_provider="libwdi")


def reg(service, path=PATH, container=EXTERNAL, compat=BT, **driver):
    return dongle_from_registry(path, {"Service": service, "CompatibleIDs": compat,
                                       "ContainerID": container}, driver)


def test_registry_states():
    assert reg("BTHUSB").state is DongleState.NEEDS_SETUP
    assert reg("").state is DongleState.NEEDS_SETUP
    d = reg("WinUSB", InfPath="oem42.inf", ProviderName="libwdi")
    assert d.state is DongleState.READY and d.adapter_id == "usb:2c4e:0115" and not d.builtin
    assert reg("WinUSB", compat=[r"USB\Class_FF"]) is None      # some other lab device
    assert not reg("BTHUSB", compat=[r"USB\Class_FF"]).supported
    assert reg("BTHUSB", path=r"USB\VID_0A12&PID_0001&MI_00\6&1").mi == 0


def test_builtin_bluetooth_is_never_touched():
    inside = reg("BTHUSB", container="{00000000-0000-0000-FFFF-FFFFFFFFFFFF}")
    intel = reg("BTHUSB", path=r"USB\VID_8087&PID_0029\5&1")
    for d in (inside, intel):
        assert d.builtin
        t = DongleTracker({d.model})
        t.update([])
        assert t.update([d]) is None and not t.unconfirmed
        for action in (ds.install, ds.restore):
            with pytest.raises(ds.SetupError):
                action(d)


def test_unknown_adapter_must_be_replugged_before_setup():
    t = DongleTracker()
    assert t.update([NEW]) is None and t.unconfirmed == [NEW]
    assert t.update([]) is None
    assert t.update([NEW]) == NEW


def test_returning_a_week_later():
    # Windows kept the setup: ready at once, even if the app never saw this dongle
    assert DongleTracker().update([READY]) == READY
    # Windows undid it: recognised, offered for repair without re-plugging
    assert DongleTracker({NEW.model}).update([NEW]) == NEW


def test_setup_and_restore_commands(tmp_path):
    a = ds.install_args(replace(NEW, name='X" & calc', mi=0), tmp_path)
    assert a[a.index("--vid") + 1] == "0x2C4E" and a[a.index("--iid") + 1] == "0"
    assert a[a.index("--name") + 1] == "X  calc" and "--silent" in a
    assert ds.restore_args(READY) == ["/delete-driver", "oem42.inf", "/uninstall", "/force"]
    for bad in (NEW, replace(READY, inf="winusb.inf"), replace(READY, inf_provider="Other lab")):
        with pytest.raises(ds.SetupError):
            ds.restore_args(bad)


# ------------------------------------------------------------------ the window
class Lab:
    """A pretend computer: which dongles are plugged in, and a pretend setup tool."""

    def __init__(self, *present):
        self.present, self.world, self.installs, self.fail = list(present), SimWorld(), 0, None

    def list(self):
        return list(self.present)

    def can_install(self):
        return True

    def install(self, d):
        self.installs += 1
        if self.fail:
            raise ds.SetupError(self.fail)
        self.present = [READY]

    def restore(self, d):
        self.present = [NEW]


@pytest.fixture
def app_factory(tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    from polar2lsl import gui, settings
    monkeypatch.setattr(settings, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(settings, "DEFAULT_LOG_FOLDER", tmp_path / "logs")
    monkeypatch.setattr(gui, "setup_logging", lambda **k: None)
    monkeypatch.setattr(gui.messagebox, "askokcancel", lambda *a, **k: True)
    monkeypatch.setattr(gui, "WATCH_EVERY_S", 0.1)
    opened = []

    def make(lab):
        try:
            root = tk.Tk()
        except tk.TclError:
            pytest.skip("no display")
        errors = []
        root.report_callback_exception = lambda *e: errors.append(e)
        # A scan and a stream each run their own event loop, so each needs its own world.
        def backend(adapter_id):
            assert adapter_id == "usb:2c4e:0115", "only the dongle may be used"
            if app.start_world:
                return lab.world.backend(adapter_id)
            return SimWorld().backend(adapter_id)
        app = gui.App(root, lab.list, backend, lab)
        app.start_world, app.errors = False, errors
        opened.append(app)
        return app

    yield make
    for app in opened:
        close(app)
        assert not app.errors, app.errors


def close(app):
    try:
        app.on_close()
        end = time.time() + 12
        while time.time() < end:
            app.root.update()
            time.sleep(0.02)
    except Exception:
        pass        # window destroyed


def until(app, pred, timeout=15, what=""):
    end = time.time() + timeout
    while time.time() < end:
        app.root.update()
        if pred():
            return
        time.sleep(0.02)
    raise AssertionError(f"{what}: {app.head.cget('text')!r} / {app.detail.cget('text')!r}")


def on(widget):
    return str(widget["state"]) == "normal"


def shows(app, text):
    return lambda: text in app.head.cget("text")


def test_first_time_then_a_week_later(app_factory):
    lab = Lab()
    app = app_factory(lab)
    until(app, shows(app, "Plug in"), what="no dongle")
    assert not on(app.next_btn)
    lab.present = [NEW]
    until(app, shows(app, "needs setup"), what="new dongle")
    lab.fail = "Administrator approval was not given"
    app.setup_btn.invoke()
    until(app, lambda: "approval was not given" in app.detail.cget("text"), what="declined")
    lab.fail = None
    app.setup_btn.invoke()
    until(app, shows(app, "Dongle ready"), what="after setup")
    assert on(app.next_btn) and lab.installs == 2
    close(app)

    # A week later, dongle already plugged in: straight to ready, no setup
    app = app_factory(lab)
    until(app, shows(app, "Dongle ready"), what="week later")
    assert lab.installs == 2 and not app.setup_btn.winfo_manager()
    close(app)

    # A week later, but Windows undid the setup: one button repairs it
    lab.present = [NEW]
    app = app_factory(lab)
    until(app, shows(app, "needs setup"), what="undone")
    assert "undone" in app.detail.cget("text")
    app.setup_btn.invoke()
    until(app, shows(app, "Dongle ready"), what="repaired")
    app.restore_btn.invoke()
    until(app, shows(app, "Dongle restored"), what="restored")


def test_scan_stream_locked_unplug_and_stop(app_factory, tmp_path):
    lab = Lab(READY)
    app = app_factory(lab)
    until(app, shows(app, "Dongle ready"))
    app.next_btn.invoke()
    app.scan_btn.invoke()
    assert app.bar.winfo_manager(), "something moves while scanning"
    until(app, shows(app, "Which strap?"), 25, "scan")
    assert not on(app.next_btn), "the strap must be chosen by the user"
    app.strap_frame.winfo_children()[0].invoke()
    assert app.strap.address.startswith(H10_ADDRESS) and on(app.next_btn)
    app.next_btn.invoke()
    app.start_world = True
    app.start_btn.invoke()
    assert "Receiving" not in app.head.cget("text") and not on(app.baseline_btn)
    assert app.bar.winfo_manager() and app.streamer.stream_name == "PolarH10_ABCD1234"
    until(app, shows(app, "Receiving from strap ABCD1234 through USB dongle"), 25, "stream")
    assert not on(app.back_btn) and not on(app.next_btn) and not on(app.start_btn)
    assert app.canvas.find_all(), "ECG is drawn"
    assert not app.bar.winfo_manager(), "nothing moves once ECG arrives"
    app.baseline_btn.invoke()
    assert app.baseline_btn["text"] == "Stop baseline"

    lab.present = []
    lab.world.unplug()
    until(app, shows(app, "Plug the dongle back in"), 25, "unplugged")
    assert not on(app.back_btn) and app.streaming()
    lab.world.plug_in()
    lab.present = [READY]
    until(app, shows(app, "Receiving"), 25, "plugged back in")
    t = app.baseline.times()
    assert t.dropouts == 1 and t.disconnected > 0.5 and t.connected > 0

    app.stop_btn.invoke()          # also finishes and saves the baseline
    assert shows(app, "Stopping")() and app.bar.winfo_manager()
    assert "Saved in baselines.csv" in app.baseline_lbl.cget("text")
    rows = (tmp_path / "logs" / "baselines.csv").read_text(encoding="utf-8-sig").splitlines()
    assert len(rows) == 2 and "ABCD1234,PolarH10_ABCD1234" in rows[1] and rows[1].endswith(",1")
    until(app, lambda: not app.streaming(), 12, "stop")
    until(app, lambda: on(app.back_btn), what="back allowed after stop")
    app.back_btn.invoke()
    assert app.step == 1


def test_stream_engine_survives_unplug():
    from polar2lsl.streamer import PolarStreamer, State
    world = SimWorld()
    s = PolarStreamer("usb:2c4e:0115", H10_ADDRESS, "PolarUnplugTest", backend_factory=world.backend)

    def wait(pred, what):
        end = time.time() + 25
        while not pred():
            assert time.time() < end, f"{what}: {s.status}"
            time.sleep(0.05)
    s.start()
    try:
        wait(lambda: s.status.total_samples > 100, "stream")
        outlet, n = s._outlet, s.status.total_samples
        world.unplug()
        wait(lambda: s.status.no_dongle, "noticed")
        world.plug_in()
        wait(lambda: s.status.state is State.STREAMING and s.status.total_samples > n + 100, "resumed")
        assert s._outlet is outlet, "the LSL stream stays open"
    finally:
        s.stop()
        s.join(10)
