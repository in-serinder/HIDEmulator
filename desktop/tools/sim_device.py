"""Software device simulator for HDL v1 (emulates ESP-01 firmware + CH9329).

Usage:  python tools/sim_device.py [--uid 48494401] [--mode 0] [--frames]
Run it next to the desktop client to test discovery, control, modes and HID
traffic without hardware. CH9329 frames are printed with --frames.
"""
from __future__ import annotations

import argparse
import os
import select
import socket
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from hidemu import protocol as P  # noqa: E402

LEASE_S = 5.0


class SimDevice:
    def __init__(self, port: int, uid: int, mode: int, frames: bool, host: str = ""):
        self.port = port
        self.uid = uid & 0xFFFFFFFF
        self.mode = mode
        self.frames = frames
        self.host = host or ("hid-%08x" % self.uid)
        self.owner = None            # (ip, port, nonce, last_seen)
        self.kb_last_seq = None
        self.stats = dict(tx_kb=0, tx_ms=0, dropped=0, crc=0, val=0, chip=0)
        self.started = time.monotonic()
        self.last_kb = bytes(8)
        self.buttons = 0

    # ------------------------------------------------------------- output log
    def emit_frame(self, cmd: int, data: bytes) -> None:
        frame = bytes([0x57, 0xAB, 0x00, cmd, len(data)]) + data
        frame += bytes([sum(frame) & 0xFF])
        if self.frames:
            print("CH9329 >", frame.hex(" "), flush=True)

    # ------------------------------------------------------------- send ack
    def ack(self, sock, addr, acked: int, seq: int, code: int, data: bytes = b""):
        payload = bytes([acked, code]) + struct.pack("<H", seq) + data
        sock.sendto(P.pack(P.T_ACK, seq, payload), addr)

    def info(self) -> bytes:
        now = time.monotonic()
        active = self.owner is not None
        remaining = int(max(0.0, LEASE_S - (now - self.owner[3])) * 1000) if active else 0
        owner_ip = P.str_to_ip(self.owner[0]) if active else 0
        host = self.host.encode("utf-8")[:19].ljust(20, bytes(1))
        return struct.pack(
            "<IHBBBB" + "IbIIHHHHB",
            self.uid, self.port, self.mode, 1 if active else 0, 1, 3,
            int(now - self.started), -48,
            self.stats["tx_kb"], self.stats["tx_ms"], self.stats["dropped"],
            self.stats["crc"], self.stats["val"], self.stats["chip"], 0,
        ) + struct.pack("<IH", owner_ip, remaining) + host

    def is_owner(self, ip: str, port: int) -> bool:
        return self.owner is not None and self.owner[0] == ip and self.owner[1] == port

    def alive(self, now: float) -> bool:
        return self.owner is not None and (now - self.owner[3]) <= LEASE_S

    def release_all(self) -> None:
        if any(self.last_kb) or self.buttons:
            self.last_kb = bytes(8)
            self.buttons = 0
            self.emit_frame(0x02, self.last_kb)

    # ------------------------------------------------------------- handlers
    def handle(self, sock, data: bytes, addr):
        try:
            mtype, seq, pl = P.unpack(data)
        except P.ProtocolError as exc:
            if str(exc) == "bad crc":
                self.stats["crc"] += 1
            return
        ip, port = addr
        now = time.monotonic()
        own = self.is_owner(ip, port)

        if mtype == P.T_PING:
            if len(pl) != 4:
                return self.ack(sock, addr, mtype, seq, P.C_BAD_LEN)
            return self.ack(sock, addr, mtype, seq, P.C_OK, self.info())

        if mtype == P.T_INFO:
            return self.ack(sock, addr, mtype, seq, P.C_OK, self.info())

        if mtype == P.T_CLAIM:
            if len(pl) != 5:
                return self.ack(sock, addr, mtype, seq, P.C_BAD_LEN)
            nonce, flags = struct.unpack("<IB", pl)
            if self.owner is not None and self.alive(now) and not own and not (flags & 1):
                return self.ack(sock, addr, mtype, seq, P.C_BUSY)
            if self.owner is not None:
                self.release_all()
            self.owner = (ip, port, nonce, now)
            self.kb_last_seq = None
            return self.ack(sock, addr, mtype, seq, P.C_OK)

        if mtype == P.T_HEARTBEAT:
            if len(pl) != 4:
                return self.ack(sock, addr, mtype, seq, P.C_BAD_LEN)
            (nonce,) = struct.unpack("<I", pl)
            if own and self.alive(now) and nonce == self.owner[2]:
                self.owner = (ip, port, nonce, now)
                return self.ack(sock, addr, mtype, seq, P.C_OK)
            return self.ack(sock, addr, mtype, seq, P.C_NOT_OWNER)

        if mtype == P.T_RELEASE:
            if own:
                self.release_all()
                self.owner = None
                return self.ack(sock, addr, mtype, seq, P.C_OK)
            return self.ack(sock, addr, mtype, seq, P.C_NOT_OWNER)

        if mtype == P.T_SET_MODE:
            if len(pl) != 1:
                return self.ack(sock, addr, mtype, seq, P.C_BAD_LEN)
            mode = pl[0]
            if mode > 3:
                return self.ack(sock, addr, mtype, seq, P.C_BAD_PARAM)
            if self.owner is not None and self.alive(now) and not own:
                return self.ack(sock, addr, mtype, seq, P.C_BUSY)
            if mode != self.mode:
                self.mode = mode
                self.release_all()
                self.kb_last_seq = None
                print("SET_MODE -> %s (pins MODE1=%d MODE0=%d)" % (
                    P.mode_name(mode), int(mode in (0, 1)), int(mode in (0, 2))), flush=True)
            return self.ack(sock, addr, mtype, seq, P.C_OK, bytes([mode]))

        if mtype == P.T_SET_CONFIG:
            if not (own and self.alive(now)):
                return self.ack(sock, addr, mtype, seq, P.C_NOT_OWNER)
            if len(pl) < 3 or pl[0] > 32:
                return self.ack(sock, addr, mtype, seq, P.C_BAD_PARAM)
            sl = pl[0]
            plen = pl[1 + sl]
            flags = pl[2 + sl + plen]
            print("SET_CONFIG ssid=%r pass=%r reboot=%d" % (
                pl[1:1 + sl].decode("utf-8", "replace"),
                pl[2 + sl:2 + sl + plen].decode("utf-8", "replace"), flags & 1), flush=True)
            return self.ack(sock, addr, mtype, seq, P.C_OK)

        if mtype in (P.T_REBOOT, P.T_FACTORY):
            if not (own and self.alive(now)):
                return self.ack(sock, addr, mtype, seq, P.C_NOT_OWNER)
            self.ack(sock, addr, mtype, seq, P.C_OK)
            print("%s requested by %s" % (P.TYPE_NAMES[mtype], ip), flush=True)
            return

        if mtype == P.T_RELEASE_ALL:
            if not (own and self.alive(now)):
                return self.ack(sock, addr, mtype, seq, P.C_NOT_OWNER)
            self.release_all()
            return self.ack(sock, addr, mtype, seq, P.C_OK)

        # ---------------- HID traffic ----------------
        allowed = own and self.alive(now)

        if mtype == P.T_KB_REPORT:
            if len(pl) != 8:
                self.stats["val"] += 1
                return
            if not allowed or self.mode == P.MODE_CUSTOM:
                self.stats["dropped"] += 1
                return
            if self.kb_last_seq is not None:
                diff = (seq - self.kb_last_seq) & 0xFFFF
                if diff == 0 or diff >= 0x8000:
                    self.stats["val"] += 1
                    return
            if pl[1] != 0:
                self.stats["val"] += 1
                return
            keys = [k for k in pl[2:8] if k]
            if any(k < 0x04 or k > 0x73 for k in keys) or len(keys) != len(set(keys)):
                self.stats["val"] += 1
                return
            self.kb_last_seq = seq
            self.last_kb = bytes(pl)
            self.stats["tx_kb"] += 1
            self.emit_frame(0x02, bytes(pl))
            return

        if mtype == P.T_MS_REL:
            if len(pl) != 4:
                self.stats["dropped"] += 1
                return
            if not allowed or self.mode not in P.MODE_ALLOWS_MS:
                self.stats["dropped"] += 1
                return
            btn, dx, dy, wheel = struct.unpack("<Bbbb", pl)
            if btn & ~self.buttons:
                print("MOUSE buttons=0x%X dx=%d dy=%d wheel=%d" % (btn, dx, dy, wheel), flush=True)
            self.buttons = btn
            self.stats["tx_ms"] += 1
            self.emit_frame(0x05, bytes([0x01, btn & 7, dx & 0xFF, dy & 0xFF, wheel & 0xFF]))
            return

        if mtype == P.T_MS_ABS:
            if len(pl) != 6:
                self.stats["dropped"] += 1
                return
            if not allowed or self.mode not in P.MODE_ALLOWS_MS:
                self.stats["dropped"] += 1
                return
            btn, x, y, wheel = struct.unpack("<BHHb", pl)
            self.stats["tx_ms"] += 1
            self.emit_frame(0x04, struct.pack("<BBHHB", 0x02, btn & 7, x & 0x0FFF, y & 0x0FFF, wheel & 0xFF))
            return

        if mtype == P.T_CUSTOM_HID:
            if not allowed or self.mode != P.MODE_CUSTOM or len(pl) > 64:
                self.stats["dropped"] += 1
                return
            self.emit_frame(0x06, bytes(pl))
            return

        self.ack(sock, addr, mtype, seq, P.C_UNSUPPORTED)

    def periodic(self) -> None:
        if self.owner is not None and not self.alive(time.monotonic()):
            print("Lease expired: %s:%d released" % (self.owner[0], self.owner[1]), flush=True)
            self.release_all()
            self.owner = None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=P.DEFAULT_PORT)
    ap.add_argument("--uid", default="48494401", help="hex device uid")
    ap.add_argument("--mode", type=int, default=0)
    ap.add_argument("--host", default="", help="hostname note shown by clients")
    ap.add_argument("--bind", default="", help="local address to bind (default all)")
    ap.add_argument("--frames", action="store_true", help="print CH9329 frames")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    dev = SimDevice(args.port, int(args.uid, 16), args.mode, args.frames, args.host)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind((args.bind, args.port))
    print("sim_device uid=%s mode=%s port=%d" % (P.format_uid(dev.uid), P.mode_name(dev.mode), args.port),
          flush=True)
    while True:
        r, _, _ = select.select([sock], [], [], 0.1)
        if r:
            try:
                data, addr = sock.recvfrom(2048)
            except OSError:
                continue
            if args.verbose:
                print("RX", addr, data.hex(), flush=True)
            try:
                dev.handle(sock, data, addr)
            except Exception as exc:  # keep simulator alive
                print("handler error:", exc, flush=True)
        dev.periodic()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
