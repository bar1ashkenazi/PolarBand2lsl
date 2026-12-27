"""
The engine shared by the GUI and the command line.

PolarStreamer runs all Bluetooth work in its own thread with its own event
loop, so the caller (e.g. the GUI) can never be blocked by it. It:
  * opens one LSL outlet that stays open for the whole session,
  * connects to the strap and starts ECG,
  * notices disconnects (link lost, or no data for WATCHDOG_S seconds),
  * reconnects automatically until stop() is called.
Every Bluetooth step has a time limit, so nothing can wait forever.
"""
from __future__ import annotations

import asyncio
import collections
import enum
import logging
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Callable

from . import protocol as P
from .backends import (AdapterError, Backend, Connection, FoundDevice, NoDongleError,
                       make_backend)
from .baseline import Baseline

log = logging.getLogger("polar2lsl")

CONNECT_TIMEOUT_S = 20
STEP_TIMEOUT_S = 10
WATCHDOG_S = 5.0          # no ECG data for this long -> treat as disconnected
MAX_RETRY_DELAY_S = 10
TRACE_S = 5                # seconds of ECG kept for the live picture


class _Stopped(Exception):
    pass


class State(str, enum.Enum):
    IDLE = "Idle"
    CONNECTING = "Connecting"
    STREAMING = "Streaming"
    RECONNECTING = "Disconnected - reconnecting"
    STOPPING = "Stopping"
    STOPPED = "Stopped"


@dataclass
class Status:
    state: State = State.IDLE
    message: str = ""
    battery: int | None = None
    heart_rate: int | None = None
    samples_per_s: float = 0.0
    seconds_since_data: float | None = None
    total_samples: int = 0
    lost_samples: int = 0
    reconnects: int = 0
    attempt: int = 0
    no_dongle: bool = False   # the dongle was unplugged; waiting for it to come back


@dataclass
class _Stats:
    total: int = 0
    last_data: float | None = None
    first_data: float | None = None
    window: list[tuple[float, int]] = field(default_factory=list)

    def new_session(self) -> None:
        self.last_data = None
        self.first_data = None
        self.window.clear()

    def add(self, n: int) -> None:
        now = time.monotonic()
        self.total += n
        if self.first_data is None:
            self.first_data = now
        self.last_data = now
        self.window.append((now, n))

    def rate(self) -> float:
        now = time.monotonic()
        self.window = [(t, n) for t, n in self.window if t > now - 5]
        if not self.window or self.first_data is None:
            return 0.0
        # the first packet carries ~0.56 s of samples, hence the small allowance
        span = min(5.0, now - self.first_data + 0.56)
        return sum(n for _, n in self.window) / span


def explain(e: BaseException) -> str:
    """Turn an exception into something a person can act on."""
    if isinstance(e, AdapterError):
        return str(e)
    if isinstance(e, asyncio.TimeoutError):
        return ("The strap did not answer in time. Check that it is worn (moist electrodes), "
                "close to the computer, and not connected to a phone or another app.")
    name = type(e).__name__
    text = str(e) or name
    if name == "BleakDeviceNotFoundError" or "not found" in text.lower():
        return ("Strap not found. Check that it is worn (moist electrodes), close by, "
                "and not connected to a phone or another app.")
    if "turned off" in text.lower() or "radio" in text.lower():
        return "Bluetooth seems to be off or unavailable on this adapter."
    if name == "ConnectionError" or "connection" in name.lower():
        return f"Bluetooth connection failed: {text}"
    return f"{name}: {text}"


def default_stream_name(strap_name: str) -> str:
    """'Polar H10 ABCD1234' -> 'PolarH10_ABCD1234', so LabRecorder's list shows which strap it is."""
    *model, sid = strap_name.split() or ["PolarH10"]
    return f"{''.join(model)}_{sid}" if model else sid


def make_outlet(stream_name: str, source_id: str):
    from pylsl import StreamInfo, StreamOutlet

    info = StreamInfo(stream_name, "ECG", 1, P.ECG_SAMPLING_FREQ, "float32", source_id)
    info.desc().append_child_value("manufacturer", "Polar")
    info.desc().append_child_value("model", "H10")
    ch = info.desc().append_child("channels").append_child("channel")
    ch.append_child_value("label", "ECG")
    ch.append_child_value("name", "ECG")
    ch.append_child_value("unit", "microvolts")
    ch.append_child_value("type", "ECG")
    return StreamOutlet(info, 74, 360)


class PolarStreamer:
    def __init__(
        self,
        adapter_id: str,
        address: str,
        stream_name: str = "PolarH10",
        on_status: Callable[[Status], None] | None = None,
        backend_factory: Callable[[str], Backend] | None = None,
        outlet=None,
        watchdog_s: float = WATCHDOG_S,
    ) -> None:
        self.adapter_id = adapter_id
        self.address = address
        self.stream_name = stream_name
        self._on_status = on_status or (lambda s: None)
        self._backend_factory = backend_factory or make_backend
        self._outlet = outlet
        self.watchdog_s = watchdog_s

        self.status = Status()
        self.baseline: Baseline | None = None      # set by the window while one is running
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop: asyncio.Event | None = None
        self._stats = _Stats()
        self._ts = P.Timestamper()
        self._warned_frame = False
        self._trace: collections.deque[int] = collections.deque(
            maxlen=TRACE_S * P.ECG_SAMPLING_FREQ)

    # ---- public API (call from any thread) ---------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._thread_main, name="polar2lsl", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Ask the worker to stop. Returns immediately; see is_running()."""
        loop, ev = self._loop, self._stop
        if loop and ev and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass

    def recent_ecg(self) -> list[int]:
        """The last few seconds of ECG (microvolts), for drawing."""
        return list(self._trace)

    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def join(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    # ---- internals ----------------------------------------------------------
    def _set(self, **changes) -> None:
        self.status = replace(self.status, **changes)
        self.status.seconds_since_data = (time.monotonic() - self._stats.last_data
                                          if self._stats.last_data is not None else None)
        self.status.samples_per_s = self._stats.rate()
        self.status.total_samples = self._stats.total
        self.status.lost_samples = self._ts.lost_samples
        try:
            self._on_status(self.status)
        except Exception:
            log.exception("status callback failed")

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._main())
        except BaseException as e:   # incl. CancelledError: never end silently
            log.exception("Unexpected error")
            self._set(state=State.STOPPED, message=f"Stopped after an unexpected error: {explain(e)}")
        finally:
            try:
                pending = [t for t in asyncio.all_tasks(loop) if not t.done()]
                for t in pending:
                    t.cancel()
                loop.run_until_complete(asyncio.wait_for(
                    asyncio.gather(*pending, return_exceptions=True), 3))
            except Exception:
                pass
            loop.close()

    async def _main(self) -> None:
        self._stop = asyncio.Event()
        if self._outlet is None:
            self._outlet = make_outlet(self.stream_name, f"PolarH10_{self.address}")
        log.info("LSL stream '%s' is open (type ECG, %d Hz)", self.stream_name, P.ECG_SAMPLING_FREQ)

        failures = 0
        ever_streamed = False
        while not self._stop.is_set():
            attempt_msg = f" (attempt {failures + 1})" if failures else ""
            self._set(state=State.RECONNECTING if ever_streamed else State.CONNECTING,
                      attempt=failures + 1,
                      message=f"Connecting to {self.address}{attempt_msg}...")
            streamed = no_dongle = False
            backend: Backend | None = None
            try:
                if not self.status.no_dongle:      # retried every second: do not fill the log
                    log.info("Connecting to %s via %s%s", self.address, self.adapter_id, attempt_msg)
                backend = self._backend_factory(self.adapter_id)
                await self._until_stopped(backend.open(), STEP_TIMEOUT_S + 10)
                self._set(no_dongle=False)
                conn = await self._until_stopped(
                    backend.connect(self.address, CONNECT_TIMEOUT_S), CONNECT_TIMEOUT_S + 10)
                try:
                    streamed = await self._stream(conn)
                finally:
                    await self._quiet(conn.close(), 6)
            except _Stopped:
                break
            except asyncio.CancelledError as e:
                # Bumble cancels pending requests when the link drops. That is a
                # disconnect, not a request to stop - unless this task itself is
                # being cancelled.
                task = asyncio.current_task()
                if task is not None and task.cancelling():
                    raise
                msg = "Bluetooth link lost."
                log.warning("Connection problem: %s", msg)
                log.debug("details", exc_info=e)
                self._set(message=msg)
                if self._stats.last_data is not None and (
                        time.monotonic() - self._stats.last_data) < self.watchdog_s + 2:
                    streamed = True
            except NoDongleError as e:
                no_dongle = True
                if not self.status.no_dongle:
                    log.warning("%s", e)
                self._set(message=str(e), no_dongle=True)
            except Exception as e:
                msg = explain(e)
                log.warning("Connection problem: %s", msg)
                log.debug("details", exc_info=True)
                self._set(message=msg)
            finally:
                if backend is not None:
                    await self._quiet(backend.close(), 6)

            if self._stop.is_set():
                break
            if streamed:
                ever_streamed = True
                failures = 0
                self.status.reconnects += 1
                delay = 1
                msg = f"Disconnected ({self.status.message}). Reconnecting in {delay} s..."
            elif no_dongle:
                failures = 0      # reconnect at once when it is plugged back in
                delay = 1
                msg = self.status.message
            else:
                failures += 1
                delay = min(2 * failures, MAX_RETRY_DELAY_S)
                msg = f"{self.status.message} Retrying in {delay} s..."
            self._set(state=State.RECONNECTING if ever_streamed else State.CONNECTING, message=msg)
            if not no_dongle:
                log.info("Retrying in %d s", delay)
            try:
                await asyncio.wait_for(self._stop.wait(), delay)
            except asyncio.TimeoutError:
                pass

        self._set(state=State.STOPPED, message="Stopped.")
        log.info("Stopped.")

    async def _until_stopped(self, coro, timeout: float):
        """Run coro with a time limit; abandon it at once if stop() is called."""
        task = asyncio.ensure_future(asyncio.wait_for(coro, timeout))
        stopper = asyncio.ensure_future(self._stop.wait())
        done, _ = await asyncio.wait({task, stopper}, return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            stopper.cancel()
            return task.result()
        task.cancel()
        try:
            await asyncio.wait_for(task, 3)
        except BaseException:
            pass
        raise _Stopped()

    @staticmethod
    async def _quiet(coro, timeout: float) -> None:
        try:
            await asyncio.wait_for(coro, timeout)
        except BaseException as e:
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            log.debug("ignored during cleanup: %r", e)

    async def _stream(self, conn: Connection) -> bool:
        """Start ECG and pump data until disconnect/stop/watchdog. Returns True if data flowed."""
        self._ts.reset()
        self._stats.new_session()
        if b := self.baseline:         # the window may clear it at any moment
            b.on_reconnect()
        log.info("Connected.")
        self._set(message="Connected. Starting ECG...")

        try:
            battery = await asyncio.wait_for(conn.read(P.BATTERY_LEVEL), STEP_TIMEOUT_S)
            self._set(battery=battery[0])
            log.info("Battery: %d%%", battery[0])
        except Exception as e:
            log.debug("battery read failed: %r", e)

        try:
            await asyncio.wait_for(conn.subscribe(P.HEART_RATE_MEASUREMENT, self._on_hr), STEP_TIMEOUT_S)
        except Exception as e:
            log.debug("heart-rate subscribe failed: %r", e)

        responses: asyncio.Queue[P.ControlResponse] = asyncio.Queue()

        def on_control(data: bytes) -> None:
            r = P.parse_control_response(data)
            log.debug("PMD control <- %s", data.hex())
            if r:
                responses.put_nowait(r)

        await asyncio.wait_for(conn.subscribe(P.PMD_CONTROL, on_control), STEP_TIMEOUT_S)
        await asyncio.wait_for(conn.subscribe(P.PMD_DATA, self._on_pmd), STEP_TIMEOUT_S)
        resp = await self._command(conn, P.ECG_START, responses)
        if resp and resp.error == P.PMD_ALREADY_IN_STATE:
            log.info("ECG was still running from a previous session; restarting it.")
            await self._command(conn, P.ECG_STOP, responses)
            resp = await self._command(conn, P.ECG_START, responses)
        if resp and not resp.ok:
            raise AdapterError(f"The strap refused to start ECG: {resp.message}")

        self._set(state=State.STREAMING, message="Streaming ECG.")
        log.info("ECG started.")
        started = time.monotonic()
        streamed = False
        while True:
            if self._stop.is_set():
                await self._quiet(conn.write(P.PMD_CONTROL, P.ECG_STOP), 3)
                return streamed
            if conn.disconnected.is_set():
                log.warning("Bluetooth link lost.")
                self._set(message="Bluetooth link lost")
                return streamed
            last = self._stats.last_data
            if last is not None and last >= started:
                streamed = True
            idle = time.monotonic() - (last if last and last >= started else started)
            if idle > self.watchdog_s:
                log.warning("No ECG data for %.0f s - treating the connection as lost.", idle)
                self._set(message=f"no data for {idle:.0f} s")
                return streamed
            self._set()
            try:
                await asyncio.wait_for(self._stop.wait(), 0.5)
            except asyncio.TimeoutError:
                pass

    async def _command(self, conn: Connection, cmd: bytes, responses) -> P.ControlResponse | None:
        while not responses.empty():
            responses.get_nowait()
        log.debug("PMD control -> %s", cmd.hex())
        await asyncio.wait_for(conn.write(P.PMD_CONTROL, cmd), STEP_TIMEOUT_S)
        try:
            return await asyncio.wait_for(responses.get(), 5)
        except asyncio.TimeoutError:
            log.debug("no PMD control response (continuing)")
            return None

    def _on_hr(self, data: bytes) -> None:
        hr = P.parse_heart_rate(data)
        if hr is not None:
            self.status.heart_rate = hr

    def _on_pmd(self, data: bytes) -> None:
        try:
            frame = P.parse_ecg_frame(data)
        except P.UnsupportedFrame as e:
            if not self._warned_frame:
                log.warning("%s", e)
                self._warned_frame = True
            return
        if frame is None or not frame.samples:
            return
        from pylsl import local_clock

        stamps = self._ts.stamp(frame.sensor_time_ns, len(frame.samples), local_clock())
        for value, ts in zip(frame.samples, stamps):
            self._outlet.push_sample([float(value)], ts)
        self._trace.extend(frame.samples)
        self._stats.add(len(frame.samples))
        if b := self.baseline:
            b.on_data(len(frame.samples) / P.ECG_SAMPLING_FREQ)


def check_dongle(adapter_id: str, backend: Backend | None = None) -> None:
    """Blocking helper: really open the dongle and switch it on. Raises if it cannot be used."""

    async def run():
        b = backend or make_backend(adapter_id)
        try:
            await asyncio.wait_for(b.open(), 25)
        finally:
            try:
                await asyncio.wait_for(b.close(), 6)
            except BaseException:
                pass

    asyncio.run(run())


def scan_for_straps(adapter_id: str, timeout: float = 8.0,
                    backend: Backend | None = None, only_polar: bool = True) -> list[FoundDevice]:
    """Blocking helper: scan and return Polar devices (strongest signal first)."""

    async def run():
        b = backend or make_backend(adapter_id)
        try:
            await asyncio.wait_for(b.open(), 25)
            return await asyncio.wait_for(b.scan(timeout), timeout + 15)
        finally:
            try:
                await asyncio.wait_for(b.close(), 6)
            except BaseException:
                pass

    devices = asyncio.run(run())
    if only_polar:
        devices = [d for d in devices if "polar" in (d.name or "").lower()]
    return sorted(devices, key=lambda d: -(d.rssi if d.rssi is not None else -999))
