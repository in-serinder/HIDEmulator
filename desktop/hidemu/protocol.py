"""HDL v1 wire protocol: framing, CRC, message types, DeviceInfo."""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from typing import Optional, Tuple

MAGIC = b"HD"
PROTO_VER = 1
DEFAULT_PORT = 42010

# message types
T_PING = 0x01
T_CLAIM = 0x02
T_RELEASE = 0x03
T_HEARTBEAT = 0x04
T_SET_MODE = 0x05
T_SET_CONFIG = 0x06
T_REBOOT = 0x07
T_FACTORY = 0x08
T_RELEASE_ALL = 0x09
T_INFO = 0x0A
T_KB_REPORT = 0x10
T_MS_REL = 0x20
T_MS_ABS = 0x21
T_CUSTOM_HID = 0x30
T_ACK = 0x80

# ack codes
C_OK = 0
C_BUSY = 1
C_NOT_OWNER = 2
C_BAD_CRC = 3
C_BAD_LEN = 4
C_BAD_MODE = 5
C_BAD_PARAM = 6
C_UNSUPPORTED = 7
C_NOT_READY = 8

TYPE_NAMES = {
    T_PING: "PING",
    T_CLAIM: "CLAIM",
    T_RELEASE: "RELEASE",
    T_HEARTBEAT: "HEARTBEAT",
    T_SET_MODE: "SET_MODE",
    T_SET_CONFIG: "SET_CONFIG",
    T_REBOOT: "REBOOT",
    T_FACTORY: "FACTORY_RESET",
    T_RELEASE_ALL: "RELEASE_ALL",
    T_INFO: "INFO",
    T_KB_REPORT: "KB",
    T_MS_REL: "MS_REL",
    T_MS_ABS: "MS_ABS",
    T_CUSTOM_HID: "CUSTOM_HID",
    T_ACK: "ACK",
}

CODE_NAMES = {
    C_OK: "OK",
    C_BUSY: "BUSY",
    C_NOT_OWNER: "NOT_OWNER",
    C_BAD_CRC: "BAD_CRC",
    C_BAD_LEN: "BAD_LEN",
    C_BAD_MODE: "BAD_MODE",
    C_BAD_PARAM: "BAD_PARAM",
    C_UNSUPPORTED: "UNSUPPORTED",
    C_NOT_READY: "NOT_READY",
}

# work modes (CH9329 MODE1, MODE0)
MODE_FULL = 0      # 1 1  keyboard + mouse + custom HID
MODE_KEYBOARD = 1  # 1 0  standard keyboard only
MODE_COMBO = 2     # 0 1  keyboard + mouse
MODE_CUSTOM = 3    # 0 0  custom HID only
MODE_COUNT = 4

MODE_ALLOWS_KB = {MODE_FULL, MODE_KEYBOARD, MODE_COMBO}
MODE_ALLOWS_MS = {MODE_FULL, MODE_COMBO}


class ProtocolError(ValueError):
    pass


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF, no reflection)."""
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def pack(msg_type: int, seq: int, payload: bytes = b"") -> bytes:
    if len(payload) > 1400:
        raise ValueError("payload too large")
    head = struct.pack("<2sBBHH", MAGIC, PROTO_VER, msg_type, seq & 0xFFFF, len(payload))
    body = head[2:] + payload
    return head + payload + struct.pack("<H", crc16(body))


def unpack(data: bytes) -> Tuple[int, int, bytes]:
    """Returns (msg_type, seq, payload). Raises ProtocolError."""
    if len(data) < 10:
        raise ProtocolError("short frame")
    if data[:2] != MAGIC:
        raise ProtocolError("bad magic")
    if data[2] != PROTO_VER:
        raise ProtocolError("bad version %d" % data[2])
    msg_type, seq, length = struct.unpack_from("<BHH", data, 3)
    if length > 1400 or len(data) != 10 + length:
        raise ProtocolError("bad length")
    (crc,) = struct.unpack_from("<H", data, 8 + length)
    if crc != crc16(data[2:8 + length]):
        raise ProtocolError("bad crc")
    return msg_type, seq, data[8:8 + length]


def mode_name(mode: int) -> str:
    return {0: "FULL", 1: "KEYBOARD", 2: "COMBO", 3: "CUSTOM"}.get(mode, "?")


def format_uid(uid: int) -> str:
    return "%08X" % (uid & 0xFFFFFFFF)


def ip_to_str(ip: int) -> str:
    return "%d.%d.%d.%d" % (ip & 0xFF, (ip >> 8) & 0xFF, (ip >> 16) & 0xFF, (ip >> 24) & 0xFF)


def str_to_ip(ip: str) -> int:
    parts = ip.strip().split(".")
    if len(parts) != 4:
        raise ValueError("invalid ip")
    v = 0
    for i, p in enumerate(parts):
        n = int(p)
        if not 0 <= n <= 255:
            raise ValueError("invalid ip")
        v |= n << (8 * i)
    return v


@dataclass
class DeviceInfo:
    uid: int = 0
    port: int = DEFAULT_PORT
    mode: int = 0
    ctrl: int = 0
    fw_major: int = 0
    fw_minor: int = 0
    uptime: int = 0
    rssi: int = 0
    tx_kb: int = 0
    tx_ms: int = 0
    dropped: int = 0
    crc_err: int = 0
    val_err: int = 0
    chip_err: int = 0
    pending: int = 0
    owner_ip: int = 0
    lease_ms: int = 0
    # optional extension (DeviceInfo >= 58 bytes): hostname note, 20 bytes zero padded
    host: str = ""
    # transport level (not from device)
    ip: str = ""
    rtt_ms: float = -1.0
    last_seen: float = 0.0

    @classmethod
    def parse(cls, data: bytes) -> "DeviceInfo":
        if len(data) < 38:
            raise ProtocolError("short DeviceInfo")
        f = struct.unpack_from("<IHBBBB" + "IbIIHHHHB", data, 0)
        owner_ip, lease_ms = struct.unpack_from("<IH", data, 32)
        host = ""
        if len(data) >= 58:
            host = data[38:58].split(bytes(1), 1)[0].decode("utf-8", "replace")
        return cls(
            uid=f[0], port=f[1], mode=f[2], ctrl=f[3], fw_major=f[4], fw_minor=f[5],
            uptime=f[6], rssi=f[7], tx_kb=f[8], tx_ms=f[9], dropped=f[10],
            crc_err=f[11], val_err=f[12], chip_err=f[13], pending=f[14],
            owner_ip=owner_ip, lease_ms=lease_ms, host=host,
        )
