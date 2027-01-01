"""In-memory loopback transport that emulates the firmware serial config port.

Used by tools/selftest.py to exercise the desktop "Configure device" page
without hardware. The protocol logic lives in hidemu.serialcfg.device_handle_line.
"""
from __future__ import annotations

import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from hidemu.serialcfg import device_handle_line  # noqa: E402

DEFAULT_STATE = {
    "uid": 0x48494401,
    "host": "hid-48494401",
    "stored_host": "",
    "stored_uid": 0,
    "ssid": "lab-wifi",
    "pass": "secret123",
    "mode": 0,
    "fw": "1.3",
    "baud": 9600,
    "ip_mode": "dhcp",
    "ip": "",
    "mask": "",
    "gw": "",
    "dns": "",
}


class LoopbackSerial:
    """Duck-typed pyserial port: only answers at the configured baud rate."""

    def __init__(self, state: dict | None = None, baudrate: int = 9600):
        self._state = dict(DEFAULT_STATE)
        if state:
            self._state.update(state)
        self.baudrate = baudrate
        self.closed = False
        self.reboots = 0
        self._rx = bytearray()
        self._line = bytearray()
        self._lock = threading.Lock()

    @property
    def state(self) -> dict:
        return self._state

    def reset_input_buffer(self) -> None:
        with self._lock:
            self._rx.clear()
            self._line.clear()

    def write(self, data: bytes) -> int:
        with self._lock:
            if self.baudrate != int(self._state.get("baud", 9600)):
                return len(data)          # wrong baud: device hears nothing
            for b in data:
                if b in (0x0D, 0x0A):
                    if self._line:
                        line = self._line.decode("utf-8", "replace")
                        self._line.clear()
                        replies = device_handle_line(self._state, line)
                        if self._state.pop("reboot_requested", False):
                            self.reboots += 1
                        for r in replies:
                            self._rx += r.encode("utf-8") + b"\r\n"
                else:
                    if len(self._line) < 1024:
                        self._line.append(b)
        return len(data)

    def flush(self) -> None:
        pass

    def read(self, size: int = 1) -> bytes:
        with self._lock:
            if self._rx:
                out = bytes(self._rx[:size])
                del self._rx[:size]
                return out
        time.sleep(0.001)
        return b""

    def close(self) -> None:
        self.closed = True
