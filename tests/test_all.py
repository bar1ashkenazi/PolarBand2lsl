"""
Run with:  python -m pytest tests -v      (or: python tests/test_all.py)

No hardware needed: uses a simulated H10 and a simulated dongle.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from polar2lsl import protocol as P                       # noqa: E402
from polar2lsl.streamer import PolarStreamer, State       # noqa: E402
from tests.fake_h10 import H10_ADDRESS, H10_NAME, SimWorld  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
for noisy in ("bumble",):
    logging.getLogger(noisy).setLevel(logging.WARNING)


# ------------------------------------------------------------- protocol units
def test_parse_ecg_frame():
    samples = [0, 1, -1, 8388607, -8388608, 1234]
    raw = (bytes([0]) + (123456789).to_bytes(8, "little") + bytes([0])
           + b"".join(s.to_bytes(3, "little", signed=True) for s in samples))
    f = P.parse_ecg_frame(raw)
    assert f.sensor_time_ns == 123456789
    assert f.samples == samples


def test_non_ecg_and_control():
    assert P.parse_ecg_frame(bytes([2]) + bytes(20)) is None
    r = P.parse_control_response(bytes([0xF0, 2, 0, 6, 0]))
    assert r.error == P.PMD_ALREADY_IN_STATE and not r.ok
    assert P.parse_heart_rate(bytes([0, 72])) == 72
    assert P.parse_heart_rate(bytes([1, 0x2C, 0x01])) == 300


def test_timestamper_spacing_and_jitter():
    ts = P.Timestamper()
    n, fs = 73, 130
    sensor = 10**18
    out = []
    for i in range(50):
        sensor += int(n * 1e9 / fs)
        arrival = 1000 + i * n / fs + 0.03 + (0.05 if i % 3 else 0)  # jittery delivery
        out.extend(ts.stamp(sensor, n, arrival))
    diffs = [b - a for a, b in zip(out, out[1:])]
    assert all(abs(d - 1 / fs) < 1e-3 for d in diffs[n * 2:]), "samples evenly spaced despite jitter"


# ------------------------------------------------------- end-to-end simulation
def _wait(pred, timeout, what):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for: {what}")


def test_scan_finds_fake_h10():
    world = SimWorld()

    async def run():
        b = world.backend()
        await b.open()
        try:
            return await b.scan(1.5)
        finally:
            await b.close()

    found = asyncio.run(run())
    assert any(d.name == H10_NAME and d.address == H10_ADDRESS for d in found), found


def test_stream_disconnect_reconnect_watchdog_stop():
    from pylsl import StreamInlet, resolve_byprop

    world = SimWorld()
    name = f"PolarTest_{uuid.uuid4().hex[:6]}"
    states = []
    streamer = PolarStreamer("usb:sim", H10_ADDRESS, name,
                             on_status=lambda s: states.append(s.state),
                             backend_factory=world.backend, watchdog_s=3)
    streamer.start()
    try:
        streams = resolve_byprop("name", name, timeout=10)
        assert streams, "LSL stream visible"
        inlet = StreamInlet(streams[0], max_buflen=120)
        inlet.open_stream(timeout=10)

        _wait(lambda: streamer.status.state == State.STREAMING and streamer.status.total_samples > 200,
              20, "first streaming")
        assert streamer.status.battery == 87
        assert streamer.status.heart_rate == 72

        # 1) strap drops the link
        world.drop_link()
        _wait(lambda: streamer.status.reconnects == 1 and streamer.status.state == State.STREAMING,
              25, "reconnect after link drop")
        assert State.RECONNECTING in states

        # 2) strap goes silent without disconnecting -> watchdog
        before = streamer.status.total_samples
        _wait(lambda: streamer.status.total_samples > before + 200, 10, "data after reconnect")
        before = streamer.status.total_samples
        world.set_silent(True)
        time.sleep(4.5)
        world.set_silent(False)
        _wait(lambda: streamer.status.reconnects == 2 and streamer.status.total_samples > before + 100,
              25, "reconnect after watchdog")

        # LSL received data with sensible timestamps
        chunk, stamps = inlet.pull_chunk(timeout=2, max_samples=100000)
        assert len(chunk) > 300, len(chunk)
        assert all(b > a for a, b in zip(stamps, stamps[1:])), "timestamps increase"
    finally:
        t0 = time.time()
        streamer.stop()
        streamer.join(10)
    assert not streamer.is_running(), "worker stopped"
    assert time.time() - t0 < 10
    assert streamer.status.state == State.STOPPED


def test_stop_while_strap_missing():
    """Strap never answers: keeps retrying, and Stop still works quickly."""
    world = SimWorld()
    streamer = PolarStreamer("usb:sim", "C0:00:00:00:00:01", f"PolarTest_{uuid.uuid4().hex[:6]}",
                             backend_factory=world.backend)
    streamer.start()
    time.sleep(3)
    assert streamer.status.state in (State.CONNECTING, State.RECONNECTING)
    t0 = time.time()
    streamer.stop()
    streamer.join(10)
    assert not streamer.is_running()
    assert time.time() - t0 < 6, f"stop took {time.time() - t0:.1f}s"


def test_cancelled_request_is_a_disconnect_not_a_crash():
    """Bumble cancels pending requests when the link drops; the worker must
    retry, not end silently (seen on real hardware)."""
    calls = {"n": 0}

    class CancelBackend:
        async def open(self): pass
        async def close(self): pass
        async def connect(self, address, timeout):
            calls["n"] += 1
            raise asyncio.CancelledError()

    streamer = PolarStreamer("usb:sim", "C0:00:00:00:00:02", f"PolarTest_{uuid.uuid4().hex[:6]}",
                             backend_factory=CancelBackend)
    streamer.start()
    time.sleep(4)
    assert streamer.is_running(), "worker thread died on CancelledError"
    assert calls["n"] >= 2, "did not retry"
    streamer.stop()
    streamer.join(10)
    assert not streamer.is_running()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            print(f"--- {name}")
            fn()
            print("    ok")


def test_dongle_setup_files(tmp_path, monkeypatch):
    from polar2lsl import dongle_setup as ds
    assert ds.parse_spec("usb:2c4e:0115#1") == (0x2C4E, 0x0115)
    fake = tmp_path / "zadig.exe"
    fake.write_bytes(b"MZ")
    monkeypatch.setattr(ds, "bundled_zadig", lambda: fake)
    monkeypatch.setattr(ds, "SETUP_DIR", tmp_path / "setup")
    folder = ds.prepare(0x2C4E, 0x0115, 'Dongle "X"')
    assert (folder / "zadig.exe").is_file()
    assert "default_driver = 0" in (folder / "zadig.ini").read_text()
    cfg = (folder / ds.preset_name(0x2C4E, 0x0115)).read_text()
    assert "VID = 0x2C4E" in cfg and "PID = 0x0115" in cfg


def test_peer_address_type():
    from bumble.hci import Address
    from polar2lsl.backends.usb_dongle import _peer_address, _transport_name
    assert _peer_address("24:AC:AC:03:61:2F", Address).address_type == Address.PUBLIC_DEVICE_ADDRESS
    assert _peer_address("24:ac:ac:03:61:2f/P", Address).address_type == Address.PUBLIC_DEVICE_ADDRESS
    assert _peer_address("C9:09:F1:4C:AA:4D", Address).address_type == Address.RANDOM_DEVICE_ADDRESS
    assert _transport_name("2c4e:0115") == "usb:[driver=rtk]2c4e:0115"
    assert _transport_name("8087:0029") == "usb:8087:0029"
