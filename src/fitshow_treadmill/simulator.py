"""In-memory treadmill simulator for tests and offline demos.

It implements the FitShow subset observed on a Toputure TP6 plus FTMS
Treadmill Data notifications, including the ``safety_key`` lock.
"""

from __future__ import annotations

import struct
from collections.abc import Callable

from .const import (
    DEFAULT_SPEED_RANGE,
    FITSHOW_LEGACY_NOTIFY,
    FITSHOW_LEGACY_WRITE,
    FITSHOW_NOTIFY,
    FITSHOW_WRITE,
    FTMS_STATUS,
    TREADMILL_DATA,
)
from .models import TreadmillStatus
from .protocol import decode_frame, encode_frame

_STATUS_CODES = {
    TreadmillStatus.IDLE: 0,
    TreadmillStatus.STOPPED: 4,
    TreadmillStatus.STARTING: 2,
    TreadmillStatus.RUNNING: 3,
    TreadmillStatus.ERROR: 5,
    TreadmillStatus.SAFETY_KEY: 6,
    TreadmillStatus.CALIBRATING: 7,
    TreadmillStatus.PAUSED: 10,
}


class SimulatedTransport:
    """Fake BLE transport that behaves like a FitShow treadmill."""

    def __init__(
        self,
        *,
        safety_key: bool = True,
        speed_range: tuple[float, float] = DEFAULT_SPEED_RANGE,
        time_step: float = 1.0,
        initial_status: TreadmillStatus = TreadmillStatus.IDLE,
        steps_reported: bool = False,
    ) -> None:
        self.safety_key = safety_key
        self.speed_bounds = (round(speed_range[0] * 10), round(speed_range[1] * 10))
        self.time_step = time_step
        self.steps_reported = steps_reported
        self.status = TreadmillStatus.SAFETY_KEY if not safety_key else initial_status
        self.speed_tenths = 0
        self.target_tenths: int | None = None
        self.elapsed_s = 0
        self.distance_m = 0.0
        self.energy_kcal = 0
        self.incline_raw = 0
        self.heart_rate = 0
        self.steps = 0
        self.countdown = 0
        self._stop_polls = 0
        self._connected = False
        self._callbacks: dict[str, Callable[[str, bytes], None]] = {}
        self._notify_uuid: str | None = None
        self.writes: list[tuple[str, bytes]] = []

    # --- Transport API -------------------------------------------------------

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def connect(self) -> None:
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    async def start_notify(self, uuid: str, callback: Callable[[str, bytes], None]) -> None:
        key = uuid.lower()
        self._callbacks[key] = callback
        if key in (FITSHOW_NOTIFY, FITSHOW_LEGACY_NOTIFY):
            self._notify_uuid = key

    async def write(self, uuid: str, data: bytes, *, response: bool = False) -> None:
        if not self._connected:
            raise RuntimeError("simulator is not connected")
        self.writes.append((uuid.lower(), data))
        if uuid.lower() not in (FITSHOW_WRITE, FITSHOW_LEGACY_WRITE):
            return
        payload = decode_frame(data)
        if payload is None:
            return
        self._handle_command(payload)

    # --- FitShow simulation --------------------------------------------------

    def _emit(self, uuid: str, data: bytes) -> None:
        callback = self._callbacks.get(uuid.lower())
        if callback is not None:
            callback(uuid.lower(), data)

    def _fitshow(self, payload: bytes) -> None:
        if self._notify_uuid is not None:
            self._emit(self._notify_uuid, encode_frame(payload))

    def _ack(self, payload: bytes) -> None:
        self._fitshow(payload)

    def _handle_command(self, payload: bytes) -> None:
        cmd = payload[0]
        par = payload[1] if len(payload) > 1 else 0
        if cmd == 0x53 and par == 0x00:  # user profile
            self._ack(bytes((0x53, 0x00)))
        elif cmd == 0x53 and par == 0x01:  # start
            self._ack(bytes((0x53, 0x01, 0x03)))
            if self.status in (TreadmillStatus.IDLE, TreadmillStatus.STOPPED):
                self.status = TreadmillStatus.STARTING
                self.countdown = 2
                self.speed_tenths = 0
                self.target_tenths = None
        elif cmd == 0x53 and par == 0x02:  # target speed
            speed = payload[2] if len(payload) > 2 else 0
            incline = payload[3] if len(payload) > 3 else 0
            if len(payload) > 3:
                self.incline_raw = struct.unpack_from("<b", bytes((incline,)), 0)[0]
            self._ack(bytes((0x53, 0x02, speed)))
            if self.status == TreadmillStatus.RUNNING:
                self.speed_tenths = speed
                self.target_tenths = speed
        elif cmd == 0x53 and par == 0x03:  # stop
            self._ack(bytes((0x53, 0x03)))
            if self.status in (
                TreadmillStatus.RUNNING,
                TreadmillStatus.STARTING,
                TreadmillStatus.PAUSED,
            ):
                self.status = TreadmillStatus.STOPPED
                self.speed_tenths = 0
                self._stop_polls = 0
        elif cmd == 0x53 and par == 0x06:  # pause
            self._ack(bytes((0x53, 0x06)))
            if self.status == TreadmillStatus.RUNNING:
                self.status = TreadmillStatus.PAUSED
                self.speed_tenths = 0
        elif cmd == 0x50 and par == 0x02:  # speed range
            self._fitshow(
                bytes((0x50, 0x02, self.speed_bounds[1], self.speed_bounds[0]))
            )
        elif cmd == 0x51:  # status query
            self._advance()
            self._send_status()
        elif cmd == 0x52:
            self._ack(bytes((0x52, par)))

    def _advance(self) -> None:
        if self.status == TreadmillStatus.STARTING:
            self.countdown -= 1
            if self.countdown <= 0:
                self.status = TreadmillStatus.RUNNING
                self.speed_tenths = self.speed_bounds[0]
                self.target_tenths = self.speed_tenths
        elif self.status == TreadmillStatus.RUNNING:
            speed_kmh = self.speed_tenths / 10
            self.elapsed_s += int(self.time_step)
            self.distance_m += speed_kmh * 1000 / 3600 * self.time_step
            if self.steps_reported:
                self.steps += int(speed_kmh * self.time_step * 30)
        elif self.status == TreadmillStatus.STOPPED:
            self._stop_polls += 1
            if self._stop_polls > 1:
                self.status = TreadmillStatus.IDLE

    def _send_status(self) -> None:
        code = _STATUS_CODES.get(self.status, 0)
        if self.status in (
            TreadmillStatus.RUNNING,
            TreadmillStatus.STOPPED,
            TreadmillStatus.PAUSED,
        ):
            elapsed = self.elapsed_s & 0xFFFF
            distance = int(self.distance_m) & 0xFFFF
            energy = self.energy_kcal & 0xFFFF
            steps = self.steps & 0xFFFF
            payload = bytes(
                (
                    0x51,
                    code,
                    self.speed_tenths & 0xFF,
                    self.incline_raw & 0xFF,
                    elapsed & 0xFF,
                    elapsed >> 8,
                    distance & 0xFF,
                    distance >> 8,
                    energy & 0xFF,
                    energy >> 8,
                    steps & 0xFF,
                    steps >> 8,
                    self.heart_rate & 0xFF,
                    0x00,
                )
            )
        else:
            payload = bytes((0x51, code, 0x00))
        self._fitshow(payload)
        self._send_ftms()

    def _send_ftms(self) -> None:
        if self.status in (
            TreadmillStatus.RUNNING,
            TreadmillStatus.STOPPED,
            TreadmillStatus.PAUSED,
        ):
            speed = self.speed_tenths * 10  # 0.01 km/h units
            distance = int(self.distance_m)
            flags = 0x058C  # speed, distance, incline, energy, hr, elapsed
            data = bytearray(struct.pack("<HH", flags, speed))
            data += distance.to_bytes(3, "little")
            data += struct.pack("<hh", self.incline_raw * 10, 0)
            data += struct.pack("<HHB", 0, 0, 0)
            data += bytes((self.heart_rate & 0xFF,))
            data += struct.pack("<H", self.elapsed_s & 0xFFFF)
            self._emit(TREADMILL_DATA, bytes(data))
        # 5-byte packet with flag 0x2001 (optional 24-bit step-count extension)
        ext = bytearray(b"\x01\x20" + self.steps.to_bytes(3, "little"))
        self._emit(TREADMILL_DATA, bytes(ext))
        status_code = 0x04 if self.status == TreadmillStatus.RUNNING else 0x01
        self._emit(FTMS_STATUS, bytes((status_code,)))
