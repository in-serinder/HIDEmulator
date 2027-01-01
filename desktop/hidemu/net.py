"""UDP transport: discovery, ownership, mode control and HID frame output."""
from __future__ import annotations

import queue
import random
import select
import socket
import struct
import threading
import time
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QThread, Signal

from . import lanscan
from . import protocol as P
from .protocol import DeviceInfo

ONLINE_TIMEOUT = 4.5
LEASE_SECONDS = 5.0
HEARTBEAT_INTERVAL = 0.5      # redundant heartbeats (device lease is 5 s)
RECLAIM_GRACE = 3.0           # keep capture alive while re-claiming after a lost lease
RECLAIM_RETRY = 0.6


class NetClient(QThread):
    log = Signal(str, str)              # level, text
    devicesChanged = Signal()
    stateChanged = Signal()
    controlLost = Signal(str)
    controlGained = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.daemon = True
        self._lock = threading.RLock()
        self._q: "queue.Queue[Tuple[str, int, bytes, str]]" = queue.Queue(maxsize=1024)
        self._running = False
        self._sock: Optional[socket.socket] = None

        self.devices: Dict[int, DeviceInfo] = {}
        self.manual: List[Tuple[str, int]] = []
        self.target_uid: Optional[int] = None
        self.target_ip: Optional[str] = None
        self.target_port: int = P.DEFAULT_PORT
        self.info: Optional[DeviceInfo] = None

        self.controlled = False
        self.lease_deadline = 0.0
        self.expected_mode: Optional[int] = None
        self.verbose_hid = False

        self.kb_tx = 0
        self.ms_tx = 0
        self.rx_packets = 0

        self._seq = random.randint(1, 0x0FFF)
        self._nonce = random.randint(1, 0xFFFFFFFF)
        self._ping_nonce = random.randint(1, 0xFFFFFFFF)
        self._pending_pings: Dict[int, float] = {}
        self._pending_info: Dict[int, float] = {}
        self._broadcast_addrs: List[Tuple[str, int]] = [("255.255.255.255", P.DEFAULT_PORT),
                                                         ("127.0.0.1", P.DEFAULT_PORT)]
        self._next_disc = 0.0
        self._next_hb = 0.0
        self._next_target_ping = 0.0
        self._reclaiming = False
        self._reclaim_deadline = 0.0
        self._reclaim_next = 0.0
        self._local_ip = ""
        self._next_online_check = 0.0
        self._online_set: set = set()
        self._ifaces: List[lanscan.Iface] = []
        self._scan_scope = "auto"
        self._scanner: Optional[lanscan.SweepScanner] = None
        self._scan_frame = P.pack(P.T_PING, 0, struct.pack("<I", self._ping_nonce))

        # relative mouse coalescing
        self._rel_btn = 0
        self._rel_sent_btn = 0
        self._rel_dx = 0
        self._rel_dy = 0
        self._rel_wheel = 0
        self._rel_dirty = False

    # ------------------------------------------------------------------ utils
    def _next_seq(self) -> int:
        self._seq = (self._seq + 1) & 0xFFFF
        return self._seq

    def _log(self, level: str, text: str) -> None:
        self.log.emit(level, text)

    def _detect_broadcasts(self) -> None:
        addrs: List[Tuple[str, int]] = [("127.0.0.1", P.DEFAULT_PORT)]
        ifaces = lanscan.list_interfaces()
        self._ifaces = ifaces
        if ifaces:
            # directed broadcast per interface; skip 255.255.255.255 because on
            # multi-homed hosts it leaves through the default route only
            addrs = [(i.broadcast, P.DEFAULT_PORT) for i in ifaces] + addrs
            self._local_ip = ifaces[0].ip
        else:
            addrs.insert(0, ("255.255.255.255", P.DEFAULT_PORT))
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.connect(("8.8.8.8", 9))
                ip = s.getsockname()[0]
                s.close()
                if ip and not ip.startswith("127."):
                    parts = ip.split(".")
                    addrs.insert(0, (".".join(parts[:3] + ["255"]), P.DEFAULT_PORT))
                    self._local_ip = ip
            except OSError:
                pass
        self._broadcast_addrs = addrs

    def set_scan_scope(self, scope: str) -> None:
        with self._lock:
            self._scan_scope = (scope or "").strip()
        if self._scanner is not None:
            self._scanner.wake()

    def scan_now(self) -> None:
        self._next_disc = 0.0
        if self._scanner is not None:
            self._scanner.wake()

    def _sweep_send(self, ip: str) -> None:
        sock = self._sock
        if sock is not None:
            try:
                sock.sendto(self._scan_frame, (ip, P.DEFAULT_PORT))
            except OSError:
                pass

    def is_online(self, uid: int) -> bool:
        d = self.devices.get(uid)
        return bool(d) and (time.monotonic() - d.last_seen) < ONLINE_TIMEOUT

    # ------------------------------------------------------------- public API
    def set_manual(self, entries: List[Tuple[str, int]]) -> None:
        with self._lock:
            self.manual = list(entries)
        self._next_disc = 0.0

    def remove_manual(self, ip: str, port: int) -> None:
        with self._lock:
            self.manual = [e for e in self.manual if e != (ip, port)]
        self.devicesChanged.emit()

    def forget_device(self, uid: int) -> None:
        with self._lock:
            self.devices.pop(uid, None)
            self._online_set.discard(uid)
        self.devicesChanged.emit()

    def select_target(self, uid: Optional[int] = None, ip: Optional[str] = None,
                      port: Optional[int] = None) -> None:
        with self._lock:
            if self.controlled:
                self._enqueue_release()
            self._reclaiming = False
            self.controlled = False
            self.expected_mode = None
            self._rel_dirty = False
            self._rel_btn = 0
            self._rel_sent_btn = 0
            self.target_uid = uid
            if uid is not None:
                d = self.devices.get(uid)
                self.target_ip = d.ip if d else None
                self.target_port = d.port if d else P.DEFAULT_PORT
                self.info = d
            else:
                self.target_ip = ip
                self.target_port = port or P.DEFAULT_PORT
                self.info = None
                for d in self.devices.values():
                    if d.ip == ip and d.port == self.target_port:
                        self.target_uid = d.uid
                        self.info = d
                        break
            if self.target_ip:
                self._log("INFO", "Target -> %s:%d%s" % (
                    self.target_ip, self.target_port,
                    ("  uid " + P.format_uid(self.target_uid)) if self.target_uid else ""))
        self._next_disc = 0.0
        self.stateChanged.emit()

    def claim(self, force: bool = False) -> None:
        with self._lock:
            if not self.target_ip:
                self._log("WARN", "No target selected")
                return
            seq = self._next_seq()
            payload = struct.pack("<IB", self._nonce, 1 if force else 0)
            self._enqueue(self.target_ip, self.target_port, P.pack(P.T_CLAIM, seq, payload),
                          "CLAIM force=%d seq=%d" % (int(force), seq))
        self._log("TX", "CLAIM%s" % (" (force)" if force else ""))

    def release(self) -> None:
        with self._lock:
            if not self.target_ip:
                return
            self._reclaiming = False
            self._enqueue_release()

    def _enqueue_release(self) -> None:
        seq = self._next_seq()
        self._enqueue(self.target_ip, self.target_port, P.pack(P.T_RELEASE, seq), "RELEASE seq=%d" % seq)
        self._log("TX", "RELEASE")

    def release_all(self) -> None:
        with self._lock:
            if not self.target_ip:
                return
            seq = self._next_seq()
            self._enqueue(self.target_ip, self.target_port, P.pack(P.T_RELEASE_ALL, seq),
                          "RELEASE_ALL seq=%d" % seq)
        self._log("TX", "RELEASE_ALL")

    def set_mode(self, mode: int) -> None:
        with self._lock:
            if not self.target_ip:
                self._log("WARN", "No target selected")
                return
            self.expected_mode = mode
            seq = self._next_seq()
            self._enqueue(self.target_ip, self.target_port, P.pack(P.T_SET_MODE, seq, bytes([mode])),
                          "SET_MODE %d seq=%d" % (mode, seq))
        self._log("TX", "SET_MODE %s" % P.mode_name(mode))

    def reboot(self) -> None:
        with self._lock:
            if not self.target_ip:
                return
            seq = self._next_seq()
            self._enqueue(self.target_ip, self.target_port, P.pack(P.T_REBOOT, seq), "REBOOT seq=%d" % seq)
        self._log("TX", "REBOOT")

    def factory_reset(self) -> None:
        with self._lock:
            if not self.target_ip:
                return
            seq = self._next_seq()
            self._enqueue(self.target_ip, self.target_port, P.pack(P.T_FACTORY, seq), "FACTORY_RESET seq=%d" % seq)
        self._log("TX", "FACTORY_RESET")

    def set_config(self, ssid: str, password: str, reboot: bool = True) -> None:
        with self._lock:
            if not self.target_ip:
                return
            sb = ssid.encode("utf-8")[:32]
            pb = password.encode("utf-8")[:64]
            payload = bytes([len(sb)]) + sb + bytes([len(pb)]) + pb + bytes([1 if reboot else 0])
            seq = self._next_seq()
            self._enqueue(self.target_ip, self.target_port, P.pack(P.T_SET_CONFIG, seq, payload),
                          "SET_CONFIG ssid=%s seq=%d" % (ssid, seq))
        self._log("TX", "SET_CONFIG ssid=%s reboot=%d" % (ssid, int(reboot)))

    def ping_target(self) -> None:
        with self._lock:
            sock = self._sock
            if self.target_ip and sock is not None:
                try:
                    self._send_ping(sock, self.target_ip, self.target_port)
                except OSError:
                    pass
        self._next_disc = 0.0

    def request_info(self) -> None:
        with self._lock:
            if not self.target_ip:
                return
            seq = self._next_seq()
            self._pending_info[seq] = time.monotonic()
            self._enqueue(self.target_ip, self.target_port, P.pack(P.T_INFO, seq), "INFO seq=%d" % seq)

    # ---- HID input paths (called from capture threads) ----
    def send_kb(self, report: bytes) -> None:
        if len(report) != 8:
            return
        with self._lock:
            if not self.controlled or not self.target_ip:
                return
            seq = self._next_seq()
            frame = P.pack(P.T_KB_REPORT, seq, bytes(report))
            dest_ip, dest_port = self.target_ip, self.target_port
            label = "KB %s seq=%d" % (report.hex(" "), seq) if self.verbose_hid else None
            self.kb_tx += 1
        self._enqueue(dest_ip, dest_port, frame, label)

    def send_mouse_rel(self, buttons: int, dx: int = 0, dy: int = 0, wheel: int = 0) -> None:
        with self._lock:
            if not self.controlled:
                return
            self._rel_btn = buttons & 0x07
            self._rel_dx += dx
            self._rel_dy += dy
            self._rel_wheel += wheel
            self._rel_dirty = True

    def send_mouse_abs(self, buttons: int, x: int, y: int, wheel: int = 0) -> None:
        with self._lock:
            if not self.controlled or not self.target_ip:
                return
            seq = self._next_seq()
            payload = struct.pack("<BHHb", buttons & 0x07, x & 0x0FFF, y & 0x0FFF, wheel)
            frame = P.pack(P.T_MS_ABS, seq, payload)
            dest_ip, dest_port = self.target_ip, self.target_port
            self.ms_tx += 1
        self._enqueue(dest_ip, dest_port, frame, None)

    def send_custom(self, data: bytes) -> None:
        with self._lock:
            if not self.controlled or not self.target_ip:
                return
            seq = self._next_seq()
            frame = P.pack(P.T_CUSTOM_HID, seq, data[:64])
            dest_ip, dest_port = self.target_ip, self.target_port
        self._enqueue(dest_ip, dest_port, frame, "CUSTOM_HID %d bytes" % min(len(data), 64))

    def shutdown(self) -> None:
        self._running = False
        if self._scanner is not None:
            self._scanner.stop()
        self.wait(1500)

    # ------------------------------------------------------------- internals
    def _enqueue(self, ip: str, port: int, frame: bytes, label: Optional[str]) -> None:
        try:
            self._q.put_nowait((ip, port, frame, label))
        except queue.Full:
            self._log("WARN", "TX queue full, frame dropped")

    def _send_ping(self, sock: socket.socket, ip: str, port: int) -> None:
        now = time.monotonic()
        seq = self._next_seq()
        self._pending_pings[seq] = now
        if len(self._pending_pings) > 128:
            self._pending_pings.clear()
        frame = P.pack(P.T_PING, seq, struct.pack("<I", self._ping_nonce))
        try:
            sock.sendto(frame, (ip, port))
        except OSError:
            pass

    def _discover(self, sock: socket.socket, now: float) -> None:
        with self._lock:
            dests = list(self._broadcast_addrs)
            for ip, port in self.manual:
                dests.append((ip, port))
            for d in self.devices.values():
                dests.append((d.ip, d.port or P.DEFAULT_PORT))
            if self.target_ip:
                dests.append((self.target_ip, self.target_port))
        seen = set()
        for ip, port in dests:
            if (ip, port) in seen:
                continue
            seen.add((ip, port))
            self._send_ping(sock, ip, port)

    def _flush_queue(self, sock: socket.socket) -> None:
        while True:
            try:
                ip, port, frame, label = self._q.get_nowait()
            except queue.Empty:
                return
            try:
                sock.sendto(frame, (ip, port))
                if label and (self.verbose_hid or not label.startswith("KB ")):
                    self._log("TX", "%s -> %s:%d" % (label, ip, port))
            except OSError as exc:
                self._log("ERR", "send to %s:%d failed: %s" % (ip, port, exc))

    def _flush_mouse(self, sock: socket.socket) -> None:
        with self._lock:
            if not self.controlled or not self.target_ip:
                self._rel_dx = self._rel_dy = self._rel_wheel = 0
                self._rel_dirty = False
                return
            if not self._rel_dirty:
                return
            btn = self._rel_btn
            dx, dy, wh = self._rel_dx, self._rel_dy, self._rel_wheel
            self._rel_dx = self._rel_dy = self._rel_wheel = 0

            cx = max(-127, min(127, dx))
            cy = max(-127, min(127, dy))
            cw = max(-127, min(127, wh))
            if not (cx or cy or cw or btn != self._rel_sent_btn):
                self._rel_dirty = False
                return
            self._rel_dx += dx - cx
            self._rel_dy += dy - cy
            self._rel_wheel += wh - cw
            self._rel_sent_btn = btn
            self._rel_dirty = bool(self._rel_dx or self._rel_dy or self._rel_wheel)
            seq = self._next_seq()
            frame = P.pack(P.T_MS_REL, seq, struct.pack("<Bbbb", btn, cx, cy, cw))
            ip, port = self.target_ip, self.target_port
            self.ms_tx += 1
            label = ("MS_REL btn=%d dx=%d dy=%d wheel=%d seq=%d" % (btn, cx, cy, cw, seq)) \
                if self.verbose_hid else None
        try:
            sock.sendto(frame, (ip, port))
            if label:
                self._log("TX", "%s -> %s:%d" % (label, ip, port))
        except OSError as exc:
            self._log("ERR", "send failed: %s" % exc)

    # ------------------------------------------------------------- RX handling
    def _on_packet(self, data: bytes, addr) -> None:
        now = time.monotonic()
        self.rx_packets += 1
        try:
            msg_type, seq, payload = P.unpack(data)
        except P.ProtocolError as exc:
            self._log("WARN", "RX invalid from %s: %s" % (addr[0], exc))
            return
        if msg_type != P.T_ACK or len(payload) < 4:
            return
        acked, code = payload[0], payload[1]
        (pseq,) = struct.unpack_from("<H", payload, 2)
        body = payload[4:]
        name = P.TYPE_NAMES.get(acked, "0x%02X" % acked)

        if code != P.C_OK:
            code_txt = P.CODE_NAMES.get(code, str(code))
            self._log("WARN", "ACK %s seq=%d -> %s" % (name, pseq, code_txt))
            if acked == P.T_HEARTBEAT and self.controlled:
                # Lease expired / device lost us (packet loss, WiFi hiccup, reboot).
                # Keep capture alive and re-claim immediately instead of dropping.
                if not self._reclaiming:
                    self._reclaiming = True
                    self._reclaim_deadline = now + RECLAIM_GRACE
                    self._reclaim_next = 0.0
                    self._log("WARN", "Lease lost (%s), re-claiming..." % code_txt)
                else:
                    self._reclaim_next = 0.0
                return
            if acked == P.T_CLAIM and self._reclaiming:
                self._reclaiming = False
                self.controlled = False
                self._rel_dirty = False
                self._log("WARN", "Re-claim rejected: %s" % code_txt)
                self.controlLost.emit(code_txt)
                self.stateChanged.emit()
                return
            lost = False
            if acked in (P.T_CLAIM, P.T_HEARTBEAT) and self.controlled:
                self.controlled = False
                lost = True
            elif acked == P.T_HEARTBEAT:
                lost = True
            if lost:
                self.controlLost.emit(code_txt)
            self.stateChanged.emit()
            return

        if acked in (P.T_PING, P.T_INFO):
            try:
                info = DeviceInfo.parse(body)
            except P.ProtocolError as exc:
                self._log("WARN", "Bad DeviceInfo: %s" % exc)
                return
            rtt = None
            if acked == P.T_PING and pseq in self._pending_pings:
                rtt = (now - self._pending_pings.pop(pseq)) * 1000.0
            elif acked == P.T_INFO and pseq in self._pending_info:
                rtt = (now - self._pending_info.pop(pseq)) * 1000.0
            info.ip = addr[0]
            if info.port == 0:
                info.port = P.DEFAULT_PORT
            info.last_seen = now
            self._upsert_device(info, rtt)
            return

        if acked == P.T_CLAIM:
            was = self.controlled
            was_reclaim = self._reclaiming
            self._reclaiming = False
            self.controlled = True
            self.lease_deadline = now + LEASE_SECONDS
            self._rel_sent_btn = 0
            self._rel_dirty = False
            self._next_hb = now + HEARTBEAT_INTERVAL
            if was or was_reclaim:
                self._log("INFO", "Control re-acquired (seq=%d)" % pseq)
            else:
                self._log("INFO", "Control acquired (seq=%d)" % pseq)
                self.controlGained.emit()
            self.stateChanged.emit()
            return

        if acked == P.T_HEARTBEAT:
            self.lease_deadline = now + LEASE_SECONDS
            return

        if acked == P.T_RELEASE:
            self._reclaiming = False
            self.controlled = False
            self.lease_deadline = 0.0
            self._log("INFO", "Control released")
            self.stateChanged.emit()
            return

        if acked == P.T_SET_MODE:
            mode = body[0] if body else self.expected_mode
            self._log("INFO", "Mode confirmed: %s" % P.mode_name(mode))
            self.expected_mode = None
            self.stateChanged.emit()
            return

        if acked == P.T_RELEASE_ALL:
            self._rel_sent_btn = 0
            self._log("INFO", "All keys released")
            return

        if acked in (P.T_REBOOT, P.T_FACTORY, P.T_SET_CONFIG):
            self._log("INFO", "ACK %s" % name)
            if acked in (P.T_REBOOT, P.T_FACTORY):
                self._reclaiming = False
                self.controlled = False
                self.stateChanged.emit()
            return

    def _upsert_device(self, info: DeviceInfo, rtt: Optional[float]) -> None:
        with self._lock:
            old = self.devices.get(info.uid)
            # a loopback reply must never override a real LAN address of the selected device
            if old is not None and old.uid == self.target_uid and info.ip.startswith("127.") \
                    and not old.ip.startswith("127."):
                info.ip = old.ip
            new_dev = old is None
            changed = new_dev
            if old is not None:
                if rtt is None:
                    info.rtt_ms = old.rtt_ms
                if old.ip != info.ip or old.mode != info.mode or old.ctrl != info.ctrl \
                        or old.port != info.port:
                    changed = True
                if info.uid not in self._online_set:
                    changed = True
            if rtt is not None:
                info.rtt_ms = rtt
            if new_dev:
                info.rtt_ms = rtt if rtt is not None else -1.0
            self.devices[info.uid] = info
            self._online_set.add(info.uid)
            if new_dev:
                self._log("INFO", "Device %s at %s:%d  fw %d.%d  mode %s" % (
                    P.format_uid(info.uid), info.ip, info.port, info.fw_major, info.fw_minor,
                    P.mode_name(info.mode)))

            target_hit = False
            if self.target_uid is not None and self.target_uid == info.uid:
                target_hit = True
            elif self.target_ip == info.ip and self.target_port == info.port:
                if self.target_uid != info.uid:
                    self.target_uid = info.uid
                target_hit = True
            elif self.target_uid is not None and self.target_ip is None:
                target_hit = True

            if target_hit:
                if self.target_ip != info.ip or self.target_port != info.port:
                    self._log("INFO", "Target moved to %s:%d" % (info.ip, info.port))
                self.target_ip = info.ip
                self.target_port = info.port
                self.info = info
        if changed:
            self.devicesChanged.emit()
        if target_hit:
            self.stateChanged.emit()

    def _periodic(self, sock: socket.socket, now: float) -> None:
        # lease expiry (paused while a seamless re-claim is in progress)
        if self.controlled and not self._reclaiming and now > self.lease_deadline:
            self.controlled = False
            self._rel_dirty = False
            self._log("WARN", "Lease expired, control released")
            self.controlLost.emit("lease expired")
            self.stateChanged.emit()

        # seamless re-claim after lease loss: retry CLAIM (non force) a few times
        if self._reclaiming and self.target_ip:
            if now > self._reclaim_deadline:
                self._reclaiming = False
                self.controlled = False
                self._rel_dirty = False
                self._log("WARN", "Re-claim timed out, control released")
                self.controlLost.emit("lease expired")
                self.stateChanged.emit()
            elif now >= self._reclaim_next:
                self._reclaim_next = now + RECLAIM_RETRY
                seq = self._next_seq()
                payload = struct.pack("<IB", self._nonce, 0)
                self._enqueue(self.target_ip, self.target_port, P.pack(P.T_CLAIM, seq, payload),
                              "CLAIM (re-claim)")

        # heartbeat (4x per lease period = tolerates several lost datagrams)
        if self.controlled and not self._reclaiming and self.target_ip and now >= self._next_hb:
            self._next_hb = now + HEARTBEAT_INTERVAL
            seq = self._next_seq()
            self._enqueue(self.target_ip, self.target_port,
                          P.pack(P.T_HEARTBEAT, seq, struct.pack("<I", self._nonce)),
                          None)

        # fast refresh of the selected device every second
        if self.target_ip and now >= self._next_target_ping:
            self._next_target_ping = now + 1.0
            seq = self._next_seq()
            self._pending_info[seq] = now
            if len(self._pending_info) > 32:
                self._pending_info.clear()
            try:
                sock.sendto(P.pack(P.T_INFO, seq), (self.target_ip, self.target_port))
            except OSError:
                pass

        # broadcast / unicast discovery every 2 s
        if now >= self._next_disc:
            self._next_disc = now + 2.0
            self._discover(sock, now)

        # online flag transitions
        if now >= self._next_online_check:
            self._next_online_check = now + 0.5
            online = {uid for uid, d in self.devices.items()
                      if (now - d.last_seen) < ONLINE_TIMEOUT}
            if online != self._online_set:
                self._online_set = online
                self.devicesChanged.emit()
                self.stateChanged.emit()

    # ------------------------------------------------------------------ thread
    def run(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock = sock
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.bind(("", 0))
            sock.setblocking(False)
        except OSError as exc:
            self._log("ERR", "socket setup failed: %s" % exc)
            return
        self._detect_broadcasts()
        self._log("INFO", "Local endpoint %s:%d, device port %d" % (
            self._local_ip or "0.0.0.0", sock.getsockname()[1], P.DEFAULT_PORT))
        for i in self._ifaces:
            self._log("INFO", "Interface %s: %s/%d bcast %s" % (i.name, i.ip, i.prefix, i.broadcast))
        self._scanner = lanscan.SweepScanner(
            self._sweep_send, lambda: self._scan_scope, self._log,
            workers=8, rate=2000.0, port=P.DEFAULT_PORT)
        self._scanner.start()
        self._running = True
        self._next_disc = 0.0
        while self._running:
            try:
                r, _, _ = select.select([sock], [], [], 0.01)
            except (OSError, ValueError):
                break
            if r:
                for _ in range(32):
                    try:
                        data, addr = sock.recvfrom(2048)
                    except (BlockingIOError, InterruptedError):
                        break
                    except OSError:
                        break
                    self._on_packet(data, addr)
            now = time.monotonic()
            self._flush_queue(sock)
            self._flush_mouse(sock)
            self._periodic(sock, now)
        if self._scanner is not None:
            self._scanner.stop()
            self._scanner = None
        try:
            sock.close()
        except OSError:
            pass
        self._sock = None
