"""
Polar H10 Bluetooth protocol: UUIDs, commands and packet decoding.

Nothing here touches Bluetooth or LSL, so it can be unit-tested on its own.
"""
from __future__ import annotations

import collections
from dataclasses import dataclass

# --- GATT UUIDs -------------------------------------------------------------
BATTERY_LEVEL = "00002a19-0000-1000-8000-00805f9b34fb"
HEART_RATE_MEASUREMENT = "00002a37-0000-1000-8000-00805f9b34fb"

# Polar Measurement Data (PMD) service
PMD_SERVICE = "fb005c80-02e7-f387-1cad-8acd2d8df0c8"
PMD_CONTROL = "fb005c81-02e7-f387-1cad-8acd2d8df0c8"
PMD_DATA = "fb005c82-02e7-f387-1cad-8acd2d8df0c8"

# --- PMD commands -------------------------------------------------------------
ECG_SAMPLING_FREQ = 130  # Hz, the only ECG rate the H10 supports

MEASUREMENT_ECG = 0x00
OP_START = 0x02
OP_STOP = 0x03

# Start ECG: sample rate 130 Hz (0x0082), resolution 14 bit (0x000E)
ECG_START = bytes([OP_START, MEASUREMENT_ECG,
                   0x00, 0x01, 0x82, 0x00,
                   0x01, 0x01, 0x0E, 0x00])
ECG_STOP = bytes([OP_STOP, MEASUREMENT_ECG])

PMD_ERRORS = {
    0: "success",
    1: "invalid op code",
    2: "invalid measurement type",
    3: "not supported",
    4: "invalid length",
    5: "invalid parameter",
    6: "already in state",
    7: "invalid resolution",
    8: "invalid sample rate",
    9: "invalid range",
    10: "invalid MTU",
    11: "invalid number of channels",
    12: "invalid state",
    13: "device in charger",
}
PMD_ALREADY_IN_STATE = 6


@dataclass
class ControlResponse:
    op_code: int
    measurement: int
    error: int

    @property
    def ok(self) -> bool:
        return self.error == 0

    @property
    def message(self) -> str:
        return PMD_ERRORS.get(self.error, f"unknown error {self.error}")


def parse_control_response(data: bytes) -> ControlResponse | None:
    """Decode a PMD control-point indication: F0 <op> <measurement> <error> ..."""
    if len(data) < 4 or data[0] != 0xF0:
        return None
    return ControlResponse(op_code=data[1], measurement=data[2], error=data[3])


@dataclass
class EcgFrame:
    sensor_time_ns: int   # sensor clock, timestamp of the LAST sample in the frame
    samples: list[int]    # microvolts


class UnsupportedFrame(Exception):
    pass


def parse_ecg_frame(data: bytes) -> EcgFrame | None:
    """
    Decode a PMD data notification. Returns None for non-ECG packets.

    Layout: [0] measurement type, [1:9] uint64 timestamp (ns), [9] frame type,
    [10:] samples. Frame type 0 = 3-byte signed little-endian samples (µV).
    """
    if len(data) < 10 or data[0] != MEASUREMENT_ECG:
        return None
    frame_type = data[9]
    if frame_type != 0x00:
        raise UnsupportedFrame(f"ECG frame type 0x{frame_type:02x} is not supported")
    ts = int.from_bytes(data[1:9], "little", signed=False)
    payload = data[10:]
    n = len(payload) // 3
    samples = [int.from_bytes(payload[3 * i:3 * i + 3], "little", signed=True)
               for i in range(n)]
    return EcgFrame(ts, samples)


def parse_heart_rate(data: bytes) -> int | None:
    """Decode the standard Heart Rate Measurement characteristic (bpm)."""
    if len(data) < 2:
        return None
    if data[0] & 0x01:
        return int.from_bytes(data[1:3], "little") if len(data) >= 3 else None
    return data[1]


class Timestamper:
    """
    Gives every ECG sample an LSL timestamp based on when the strap measured it,
    not when the packet happened to arrive.

    The strap stamps each frame with its own clock. We map that clock onto the
    LSL clock with an offset equal to the *smallest* observed delay over a
    sliding window (the least-delayed packet is the best estimate of the true
    offset; the window lets it follow slow clock drift). Spacing between
    samples comes from the strap's own clock as well.
    """

    WINDOW_S = 30.0
    MIN_DT = 1 / 140
    MAX_DT = 1 / 120

    def __init__(self, fs: float = ECG_SAMPLING_FREQ):
        self.fs = fs
        self.reset()

    def reset(self) -> None:
        self._prev_sensor_s: float | None = None
        self._offsets: collections.deque[tuple[float, float]] = collections.deque()
        self.lost_samples = 0

    def stamp(self, sensor_time_ns: int, n: int, arrival: float) -> list[float]:
        if n == 0:
            return []
        nominal_dt = 1.0 / self.fs
        sensor_s = sensor_time_ns / 1e9

        dt = nominal_dt
        if self._prev_sensor_s is not None:
            elapsed = sensor_s - self._prev_sensor_s
            if elapsed > 0:
                est = elapsed / n
                if self.MIN_DT <= est <= self.MAX_DT:
                    dt = est
                elif est > self.MAX_DT and elapsed < 60:
                    # Packets went missing between this frame and the previous one
                    self.lost_samples += max(0, round(elapsed / nominal_dt) - n)
        self._prev_sensor_s = sensor_s

        if sensor_time_ns == 0:
            # Strap gave no clock: fall back to arrival time
            last = arrival
        else:
            off = arrival - sensor_s
            while self._offsets and self._offsets[0][0] < arrival - self.WINDOW_S:
                self._offsets.popleft()
            while self._offsets and self._offsets[-1][1] >= off:
                self._offsets.pop()          # keep a monotonic deque -> O(1) min
            self._offsets.append((arrival, off))
            last = sensor_s + self._offsets[0][1]

        return [last - (n - 1 - k) * dt for k in range(n)]
