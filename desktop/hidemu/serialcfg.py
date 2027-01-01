"""Serial (UART) device configuration protocol client.

Line protocol shared with the ESP-01 firmware (see docs/PROTOCOL.md section 8):

    HID?                                    -> HID! HIDEMU/1 fw=1.2 uid=1A2B3C4D host=hid-1a2b3c4d mode=0 ip=dhcp
    HID! GET                                -> CFG uid=.. host=".." ssid=".." pass=".." ip=dhcp|ip=.. mask=.. gw=.. dns=.. mode=.. fw=..
    HID! SET ssid=".." pass=".." uid=.. host=".." [ip=dhcp | ip=<addr> mask=.. gw=.. dns=..]
                                            -> OK SET ...
    HID! REBOOT                             -> OK REBOOT
    errors                                  -> ERR <reason>

Values are quoted; inside quotes: \\" \\\\ \\n \\r escapes.  Everything is ASCII
(UTF-8 bytes for SSID/password/passphrase are passed through unchanged).
"""
from __future__ import annotations

import ipaddress
import re
import threading
import time
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Signal

TAG_HELLO = "HID! HIDEMU/1"
TAG_CFG = "CFG"
TAG_OK_SET = "OK SET"
TAG_OK_REBOOT = "OK REBOOT"
BAUD_CANDIDATES = [9600, 115200, 57600, 38400, 19200, 4800]
HEX_RE = re.compile(r"^[0-9A-Fa-f]{1,8}$")
HOST_RE = re.compile(r"^[a-z0-9-]{1,16}$")
V4_RE = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$")


class SerialCfgError(Exception):
    pass


# --------------------------------------------------------------------- codec
def escape_value(val: str) -> str:
    out = []
    for ch in val:
        if ch in ('"', "\\"):
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        else:
            out.append(ch)
    return "".join(out)


def quote_value(val: str) -> str:
    return '"' + escape_value(val) + '"'


def parse_kv(text: str) -> Dict[str, str]:
    """Parse `key=value key="quoted value"` into a dict."""
    result: Dict[str, str] = {}
    i, n = 0, len(text)
    while i < n:
        while i < n and text[i] == " ":
            i += 1
        if i >= n:
            break
        k0 = i
        while i < n and text[i] not in "= ":
            i += 1
        key = text[k0:i]
        if i >= n or text[i] != "=":
            break
        i += 1
        if i < n and text[i] == '"':
            i += 1
            buf = []
            while i < n and text[i] != '"':
                c = text[i]
                if c == "\\" and i + 1 < n:
                    i += 1
                    e = text[i]
                    buf.append("\n" if e == "n" else "\r" if e == "r" else e)
                else:
                    buf.append(c)
                i += 1
            if i < n and text[i] == '"':
                i += 1
            val = "".join(buf)
        else:
            v0 = i
            while i < n and text[i] != " ":
                i += 1
            val = text[v0:i]
        if key:
            result[key] = val
    return result


def _info_from_kv(kv: Dict[str, str]) -> Dict[str, object]:
    uid_text = kv.get("uid", "").upper()
    try:
        uid = int(uid_text, 16) if uid_text else 0
    except ValueError:
        uid = 0
    info: Dict[str, object] = {
        "uid": uid,
        "uid_text": "%08X" % uid,
        "host": kv.get("host", ""),
        "mode": kv.get("mode", ""),
        "fw": kv.get("fw", ""),
    }
    if "ssid" in kv:
        info["ssid"] = kv.get("ssid", "")
    if "pass" in kv:
        info["pass"] = kv.get("pass", "")
    if "ip" in kv:
        info["net_supported"] = True
        val = kv.get("ip", "")
        if val == "dhcp":
            info["net_mode"] = "dhcp"
        else:
            info["net_mode"] = "static"
            info["ip"] = val
            for k in ("mask", "gw", "dns"):
                if k in kv:
                    info[k] = kv.get(k, "")
    return info


def _parse_v4(text: str) -> ipaddress.IPv4Address:
    t = (text or "").strip()
    if not V4_RE.match(t):
        raise ValueError("format")
    return ipaddress.IPv4Address(t)


def _host_ok(addr: ipaddress.IPv4Address) -> bool:
    n = int(addr)
    first = n >> 24
    return first not in (0, 127, 0xFF) and first < 224


def _mask_ok(addr: ipaddress.IPv4Address) -> bool:
    v = int(addr)
    if v == 0:
        return False
    inv = (~v) & 0xFFFFFFFF
    return (inv & (inv + 1)) == 0


def validate_net(mode: str, ip: str = "", mask: str = "", gw: str = "",
                 dns: str = "") -> Dict[str, str]:
    """Validate the IP configuration; raises ValueError(code) with firmware codes."""
    mode = (mode or "dhcp").strip().lower()
    if mode not in ("dhcp", "static"):
        raise ValueError("ip")
    if mode == "dhcp":
        return {"mode": "dhcp"}
    try:
        ip_a = _parse_v4(ip)
    except ValueError:
        raise ValueError("ip")
    if not _host_ok(ip_a):
        raise ValueError("ip")
    try:
        mask_a = _parse_v4(mask)
    except ValueError:
        raise ValueError("mask")
    if not _mask_ok(mask_a):
        raise ValueError("mask")
    net = ipaddress.IPv4Network("%s/%s" % (ip_a, mask_a), strict=False)
    if net.prefixlen < 31 and ip_a in (net.network_address, net.broadcast_address):
        raise ValueError("ip")
    try:
        gw_a = _parse_v4(gw)
    except ValueError:
        raise ValueError("gw")
    if not _host_ok(gw_a) or gw_a == ip_a:
        raise ValueError("gw")
    if gw_a not in net:
        raise ValueError("gw")
    if net.prefixlen < 31 and gw_a in (net.network_address, net.broadcast_address):
        raise ValueError("gw")
    dns_text = (dns or "").strip()
    if dns_text == "":
        dns_a = ipaddress.IPv4Address("0.0.0.0")
    else:
        try:
            dns_a = _parse_v4(dns_text)
        except ValueError:
            raise ValueError("dns")
        if int(dns_a) != 0 and not _host_ok(dns_a):
            raise ValueError("dns")
    return {"mode": "static", "ip": str(ip_a), "mask": str(mask_a),
            "gw": str(gw_a), "dns": str(dns_a)}


def _static_ok(ip: str, mask: str, gw: str, dns: str) -> bool:
    try:
        validate_net("static", ip, mask, gw, dns)
        return True
    except ValueError:
        return False


def parse_hello(line: str) -> Optional[Dict[str, object]]:
    if not line.startswith(TAG_HELLO):
        return None
    info = _info_from_kv(parse_kv(line[len(TAG_HELLO):]))
    info["tag"] = "HIDEMU/1"
    return info


def parse_cfg(line: str) -> Optional[Dict[str, object]]:
    for prefix in (TAG_CFG, TAG_OK_SET):
        if line.startswith(prefix + " "):
            return _info_from_kv(parse_kv(line[len(prefix):]))
    return None


def is_printable_line(raw: bytes) -> bool:
    if not raw:
        return False
    for b in raw:
        if b == 9:
            continue
        if b < 0x20 or b > 0x7E:
            return False
    return True


def normalize_uid_text(text: str) -> str:
    """Validate the UID entry. Empty / 'random' -> random; 'auto' -> chip id."""
    t = (text or "").strip()
    if t == "" or t.lower() == "random":
        return "random"
    if t.lower() == "auto":
        return "auto"
    if t.lower().startswith("0x"):
        t = t[2:]
    if not HEX_RE.match(t):
        raise ValueError("uid")
    if int(t, 16) == 0:
        raise ValueError("uid")
    return "%08X" % int(t, 16)


def validate_host(text: str) -> str:
    h = (text or "").strip().lower()
    if not HOST_RE.match(h):
        raise ValueError("host")
    return h


def build_set_line(ssid: str, password: str, uid_token: str, host: str,
                   net: Optional[Dict[str, str]] = None) -> str:
    line = "HID! SET ssid=%s pass=%s uid=%s host=%s" % (
        quote_value(ssid), quote_value(password), uid_token, quote_value(host))
    if net is not None:
        if net.get("mode") == "static":
            line += " ip=%s mask=%s gw=%s dns=%s" % (
                net["ip"], net["mask"], net["gw"], net.get("dns") or "0.0.0.0")
        else:
            line += " ip=dhcp"
    return line


# ------------------------------------------------- firmware reference logic
def device_handle_line(state: Dict[str, object], line: str) -> List[str]:
    """Reference implementation of the firmware side (used by tests)."""
    t = line.strip(" \t\r\n")
    if not t:
        return []
    if t == "HID?":
        ip_txt = (str(state.get("ip", "")) if state.get("ip_mode") == "static" and state.get("ip")
                  else "dhcp")
        return ["HID! HIDEMU/1 fw=%s uid=%08X host=%s mode=%d ip=%s" % (
            state.get("fw", "1.2"), state["uid"], state["host"], state.get("mode", 0), ip_txt)]
    if not t.startswith("HID!"):
        return []
    cmd = t[4:].lstrip(" ")
    if cmd == "GET" or cmd.startswith("GET "):
        return [_cfg_reply(state, "CFG")]
    if cmd.startswith("SET "):
        return [_handle_set(state, cmd[4:])]
    if cmd == "REBOOT":
        state["reboot_requested"] = True
        return ["OK REBOOT"]
    return ["ERR UNKNOWN"]


def _cfg_reply(state: Dict[str, object], prefix: str) -> str:
    if state.get("ip_mode", "dhcp") == "static":
        net_txt = " ip=%s mask=%s gw=%s dns=%s" % (
            state.get("ip", ""), state.get("mask", ""), state.get("gw", ""),
            state.get("dns") or "0.0.0.0")
    else:
        net_txt = " ip=dhcp"
    return "%s uid=%08X host=%s ssid=%s pass=%s%s mode=%d fw=%s" % (
        prefix, state["uid"], quote_value(str(state["host"])), quote_value(str(state["ssid"])),
        quote_value(str(state["pass"])), net_txt, state.get("mode", 0), state.get("fw", "1.2"))


def _handle_set(state: Dict[str, object], args: str) -> str:
    ssid = str(state["ssid"])
    pw = str(state["pass"])
    host = str(state.get("stored_host", ""))
    uid = int(state.get("stored_uid", 0))
    ip_mode = str(state.get("ip_mode", "dhcp"))
    net_ip = str(state.get("ip", ""))
    net_mask = str(state.get("mask", ""))
    net_gw = str(state.get("gw", ""))
    net_dns = str(state.get("dns", ""))
    i, n = 0, len(args)
    while i < n:
        while i < n and args[i] == " ":
            i += 1
        if i >= n:
            break
        k0 = i
        while i < n and args[i] not in "= ":
            i += 1
        key = args[k0:i]
        if i >= n or args[i] != "=":
            return "ERR SYNTAX"
        i += 1
        if i < n and args[i] == '"':
            i += 1
            buf = []
            while i < n and args[i] != '"':
                c = args[i]
                if c == "\\" and i + 1 < n:
                    i += 1
                    e = args[i]
                    buf.append("\n" if e == "n" else "\r" if e == "r" else e)
                else:
                    buf.append(c)
                i += 1
            if i >= n or args[i] != '"':
                return "ERR SYNTAX"
            i += 1
            val = "".join(buf)
        else:
            v0 = i
            while i < n and args[i] != " ":
                i += 1
            val = args[v0:i]
        if key == "ssid":
            if not 1 <= len(val) <= 32:
                return "ERR ssid"
            ssid = val
        elif key == "pass":
            if len(val) > 64:
                return "ERR pass"
            pw = val
        elif key == "uid":
            if val == "random":
                uid = int(time.time_ns() & 0xFFFFFFFF) or 0x12345678
            elif val == "auto":
                uid = 0
            else:
                h = val[2:] if val.lower().startswith("0x") else val
                if not HEX_RE.match(h) or int(h, 16) == 0:
                    return "ERR uid"
                uid = int(h, 16)
        elif key == "host":
            h = val.lower()
            if not HOST_RE.match(h):
                return "ERR host"
            host = h
        elif key == "ip":
            if val == "dhcp":
                ip_mode = "dhcp"
            elif val == "static":
                ip_mode = "static"
            else:
                try:
                    a = _parse_v4(val)
                except ValueError:
                    return "ERR ip"
                if not _host_ok(a):
                    return "ERR ip"
                net_ip = str(a)
                ip_mode = "static"
        elif key in ("mask", "gw", "dns"):
            try:
                a = _parse_v4(val)
            except ValueError:
                return "ERR " + key
            if key == "mask":
                if not _mask_ok(a):
                    return "ERR mask"
            elif key == "gw":
                if not _host_ok(a):
                    return "ERR gw"
            else:
                if int(a) != 0 and not _host_ok(a):
                    return "ERR dns"
            if key == "mask":
                net_mask = str(a)
            elif key == "gw":
                net_gw = str(a)
            else:
                net_dns = str(a)
        else:
            return "ERR key"
    if ip_mode == "static" and not _static_ok(net_ip, net_mask, net_gw, net_dns):
        return "ERR net"
    state["ip_mode"] = ip_mode
    state["ip"] = net_ip
    state["mask"] = net_mask
    state["gw"] = net_gw
    state["dns"] = net_dns
    state["ssid"] = ssid
    state["pass"] = pw
    state["stored_host"] = host
    state["stored_uid"] = uid
    state["host"] = host or ("hid-%08x" % state["uid"])
    if uid:
        state["uid"] = uid
        if not host:
            state["host"] = "hid-%08x" % uid
    return _cfg_reply(state, "OK SET")


# ------------------------------------------------------------------- client
class SerialConfigClient(QObject):
    log = Signal(str, str)            # level, text
    busyChanged = Signal(bool)
    identified = Signal(dict)
    identifyFailed = Signal(str)
    configRead = Signal(dict)
    configSaved = Signal(dict, bool)  # cfg, rebooted
    failed = Signal(str)
    closed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ser = None
        self._port = ""
        self._baud = 0
        self._state_lock = threading.Lock()
        self._busy = False

    # ------------------------------------------------------------ port access
    @staticmethod
    def available_ports() -> List[Tuple[str, str]]:
        try:
            from serial.tools import list_ports
        except Exception:
            return []
        out = []
        for p in list_ports.comports():
            desc = p.description or ""
            if desc and desc.lower() not in ("n/a", "unknown"):
                out.append((p.device, "%s  -  %s" % (p.device, desc)))
            else:
                out.append((p.device, p.device))
        return out

    def is_open(self) -> bool:
        return self._ser is not None

    def open_port(self, port: str) -> bool:
        self.close()
        try:
            import serial
        except Exception as exc:
            self.log.emit("ERR", "pyserial missing: %s" % exc)
            return False
        try:
            ser = serial.Serial(port=port, baudrate=BAUD_CANDIDATES[0], timeout=0.02, write_timeout=1.0)
        except Exception as exc:
            self.log.emit("ERR", "open %s failed: %s" % (port, exc))
            return False
        with self._state_lock:
            self._ser = ser
            self._port = port
            self._baud = BAUD_CANDIDATES[0]
        self.log.emit("INFO", "Port %s opened (%d 8N1)" % (port, BAUD_CANDIDATES[0]))
        return True

    def attach(self, transport) -> None:
        """Attach an alternative transport (tests / loopback)."""
        self.close()
        with self._state_lock:
            self._ser = transport
            self._port = "loopback"
            self._baud = getattr(transport, "baudrate", 9600)
        self.log.emit("INFO", "Loopback transport attached")

    def close(self) -> None:
        with self._state_lock:
            ser, self._ser = self._ser, None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
            self.log.emit("INFO", "Port closed")
            self.closed.emit()

    # ------------------------------------------------------------- raw helpers
    def _write_line(self, line: str) -> None:
        ser = self._ser
        if ser is None:
            raise SerialCfgError("port not open")
        data = (line + "\r\n").encode("utf-8")
        self.log.emit("TX", line)
        ser.write(data)
        try:
            ser.flush()
        except Exception:
            pass

    def _read_line(self, deadline: float) -> Optional[str]:
        ser = self._ser
        if ser is None:
            return None
        buf = bytearray()
        while time.monotonic() < deadline:
            try:
                ch = ser.read(1)
            except Exception as exc:
                raise SerialCfgError(str(exc))
            if not ch:
                if buf:
                    # incomplete line at timeout is discarded
                    return None
                continue
            b = ch[0]
            if b in (0x0A, 0x0D):
                if buf:
                    text = buf.decode("utf-8", "replace")
                    buf.clear()
                    self.log.emit("RX", text)
                    return text
                continue
            buf.append(b)
            if len(buf) > 1024:
                buf.clear()
        if buf:
            text = buf.decode("utf-8", "replace")
            self.log.emit("RX", text)
            return text
        return None

    def _request(self, line: str, expect: Tuple[str, ...], timeout: float = 1.6) -> str:
        self._write_line(line)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            rx = self._read_line(deadline)
            if rx is None:
                continue
            if rx.startswith("ERR"):
                raise SerialCfgError(rx[4:].strip() or "error")
            for prefix in expect:
                if rx.startswith(prefix):
                    return rx
        raise SerialCfgError("timeout")

    # ------------------------------------------------------------ worker glue
    def _spawn(self, name: str, fn) -> None:
        def runner():
            try:
                fn()
            except SerialCfgError as exc:
                self.log.emit("ERR", "%s" % exc)
                self.failed.emit(str(exc))
            except Exception as exc:
                self.log.emit("ERR", "%s: %s" % (type(exc).__name__, exc))
                self.failed.emit(str(exc))
            finally:
                with self._state_lock:
                    self._busy = False
                self.busyChanged.emit(False)
        with self._state_lock:
            if self._busy:
                return
            if self._ser is None:
                self.failed.emit("port not open")
                return
            self._busy = True
        self.busyChanged.emit(True)
        t = threading.Thread(target=runner, name=name, daemon=True)
        t.start()

    # ----------------------------------------------------------- public async
    def identify_async(self) -> None:
        self._spawn("cfg-identify", self._probe)

    def read_async(self) -> None:
        self._spawn("cfg-read", self._read)

    def save_async(self, ssid: str, password: str, uid_text: str, host: str, reboot: bool,
                   net: Optional[Dict[str, str]] = None) -> None:
        def job():
            uid_token = normalize_uid_text(uid_text)
            host_norm = validate_host(host)
            ssid_b = ssid.encode("utf-8")
            if not 1 <= len(ssid_b) <= 32:
                raise SerialCfgError("ERR ssid")
            if len(password.encode("utf-8")) > 64:
                raise SerialCfgError("ERR pass")
            net_norm = None
            if net is not None:
                try:
                    net_norm = validate_net(net.get("mode", "dhcp"), net.get("ip", ""),
                                            net.get("mask", ""), net.get("gw", ""),
                                            net.get("dns", ""))
                except ValueError as exc:
                    raise SerialCfgError("ERR %s" % exc)
            line = build_set_line(ssid, password, uid_token, host_norm, net_norm)
            rx = self._request(line, (TAG_OK_SET,))
            cfg = parse_cfg(rx) or {}
            rebooted = False
            if reboot:
                try:
                    self._request("HID! REBOOT", (TAG_OK_REBOOT,), timeout=1.0)
                    rebooted = True
                except SerialCfgError as exc:
                    self.log.emit("WARN", "REBOOT not acknowledged: %s" % exc)
            self.configSaved.emit(cfg, rebooted)
        self._spawn("cfg-save", job)

    def reboot_async(self) -> None:
        def job():
            self._request("HID! REBOOT", (TAG_OK_REBOOT,), timeout=1.0)
            self.configSaved.emit({}, True)
        self._spawn("cfg-reboot", job)

    # ----------------------------------------------------------- thread bodies
    def _probe(self) -> None:
        ser = self._ser
        try:
            current_baud = int(getattr(ser, "baudrate", 0) or 0)
        except Exception:
            current_baud = 0
        order = list(BAUD_CANDIDATES)
        if current_baud in order:
            order.remove(current_baud)
            order.insert(0, current_baud)
        for baud in order:
            try:
                ser.baudrate = baud
            except Exception:
                continue
            time.sleep(0.04)
            try:
                ser.reset_input_buffer()
            except Exception:
                pass
            self.log.emit("INFO", "Probe at %d bps" % baud)
            for _attempt in range(2):
                self._write_line("HID?")
                deadline = time.monotonic() + 0.45
                while time.monotonic() < deadline:
                    rx = self._read_line(deadline)
                    if rx is None:
                        continue
                    info = parse_hello(rx)
                    if info is not None:
                        self._baud = baud
                        info["baud"] = baud
                        self.identified.emit(info)
                        return
        self.identifyFailed.emit("no HIDEMU device answered")

    def _read(self) -> None:
        rx = self._request("HID! GET", (TAG_CFG,))
        cfg = parse_cfg(rx) or {}
        self.configRead.emit(cfg)
