"""LAN interface detection and multithreaded unicast sweep discovery.

Broadcast discovery is unreliable on enterprise / guest WiFi: APs often drop
limited broadcasts (255.255.255.255), VLANs and client isolation block them,
and assuming a /24 breaks directed broadcasts on /16 or /23 networks.  This
module enumerates the real IPv4 interfaces (address + prefix length), derives
directed broadcast addresses, and sweeps host ranges with a small worker pool
of UDP PING datagrams.  Any device answering is picked up by the regular
receive path, exactly like a broadcast reply.

Sweep scope syntax (comma separated):
    auto                local /24 of every interface (and the subnet itself
                        when its prefix is >= 24)  [default]
    10.22.183.0/24      CIDR block, prefix must be 16..32
    10.22.183.*         same as /24
    10.22.183.1-254     last-octet range
    10.22.183.1-10.22.183.254
    10.22.183.104       single host
"""
from __future__ import annotations

import ipaddress
import queue
import socket
import sys
import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable, List, Optional, Sequence, Set, Tuple


@dataclass(frozen=True)
class Iface:
    name: str
    ip: str
    prefix: int
    broadcast: str


def _mk_iface(name: str, ip: str, prefix: int) -> Optional[Iface]:
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return None
    if addr.is_loopback or addr.is_link_local or addr.is_unspecified or addr.is_multicast:
        return None
    prefix = max(1, min(32, int(prefix)))
    net = ipaddress.IPv4Network("%s/%d" % (ip, prefix), strict=False)
    return Iface(name=name, ip=str(addr), prefix=prefix, broadcast=str(net.broadcast_address))


# --------------------------------------------------------------- platforms
def _ifaces_windows() -> List[Iface]:
    import ctypes
    from ctypes import wintypes

    AF_INET = 2
    GAA_FLAGS = 0x0002 | 0x0004 | 0x0008      # skip anycast / multicast / dns
    ERROR_BUFFER_OVERFLOW = 111

    class SOCKET_ADDRESS(ctypes.Structure):
        _fields_ = [("lpSockaddr", ctypes.c_void_p), ("iSockaddrLength", ctypes.c_int)]

    class UNICAST(ctypes.Structure):
        pass

    UNICAST._fields_ = [
        ("Length", wintypes.ULONG),
        ("Flags", wintypes.DWORD),
        ("Next", ctypes.POINTER(UNICAST)),
        ("Address", SOCKET_ADDRESS),
        ("PrefixOrigin", ctypes.c_int),
        ("SuffixOrigin", ctypes.c_int),
        ("DadState", ctypes.c_int),
        ("ValidLifetime", wintypes.ULONG),
        ("PreferredLifetime", wintypes.ULONG),
        ("LeaseLifetime", wintypes.ULONG),
        ("OnLinkPrefixLength", ctypes.c_ubyte),
    ]

    class ADAPTER(ctypes.Structure):
        pass

    ADAPTER._fields_ = [
        ("Length", wintypes.ULONG),
        ("IfIndex", wintypes.DWORD),
        ("Next", ctypes.POINTER(ADAPTER)),
        ("AdapterName", ctypes.c_char_p),
        ("FirstUnicastAddress", ctypes.POINTER(UNICAST)),
        ("FirstAnycastAddress", ctypes.c_void_p),
        ("FirstMulticastAddress", ctypes.c_void_p),
        ("FirstDnsServerAddress", ctypes.c_void_p),
        ("DnsSuffix", wintypes.LPWSTR),
        ("Description", wintypes.LPWSTR),
        ("FriendlyName", wintypes.LPWSTR),
        ("PhysicalAddress", ctypes.c_ubyte * 8),
        ("PhysicalAddressLength", wintypes.ULONG),
        ("Flags", wintypes.ULONG),
        ("Mtu", wintypes.ULONG),
        ("IfType", wintypes.ULONG),
        ("OperStatus", ctypes.c_int),
    ]

    try:
        fn = ctypes.windll.iphlpapi.GetAdaptersAddresses
    except Exception:
        return []
    fn.argtypes = [wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p,
                   ctypes.POINTER(ADAPTER), ctypes.POINTER(wintypes.ULONG)]
    fn.restype = wintypes.ULONG
    size = wintypes.ULONG(16384)
    buf = ctypes.create_string_buffer(size.value)
    rv = fn(AF_INET, GAA_FLAGS, None, ctypes.cast(buf, ctypes.POINTER(ADAPTER)), ctypes.byref(size))
    if rv == ERROR_BUFFER_OVERFLOW:
        buf = ctypes.create_string_buffer(size.value)
        rv = fn(AF_INET, GAA_FLAGS, None, ctypes.cast(buf, ctypes.POINTER(ADAPTER)), ctypes.byref(size))
    if rv != 0:
        return []
    out: List[Iface] = []
    node = ctypes.cast(buf, ctypes.POINTER(ADAPTER))
    while node:
        a = node.contents
        if a.OperStatus == 1:                  # IfOperStatusUp
            name = a.FriendlyName if a.FriendlyName else "eth"
            u = a.FirstUnicastAddress
            while u:
                sa = u.contents.Address
                if sa.lpSockaddr and sa.iSockaddrLength >= 8:
                    raw = ctypes.string_at(sa.lpSockaddr, 8)
                    ip = socket.inet_ntoa(raw[4:8])   # sockaddr_in: family, port, addr
                    iface = _mk_iface(str(name), ip, int(u.contents.OnLinkPrefixLength))
                    if iface is not None:
                        out.append(iface)
                u = u.contents.Next
        node = a.Next
    return out


def _ifaces_linux() -> List[Iface]:
    out: List[Iface] = []
    try:
        import fcntl
        import struct
    except Exception:
        return out
    SIOCGIFADDR = 0x8915
    SIOCGIFNETMASK = 0x891B
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        for _idx, name in socket.if_nameindex():
            req = struct.pack("256s", name.encode("utf-8", "ignore")[:15])
            try:
                addr = fcntl.ioctl(s.fileno(), SIOCGIFADDR, req)
                mask = fcntl.ioctl(s.fileno(), SIOCGIFNETMASK, req)
            except OSError:
                continue
            ip = socket.inet_ntoa(addr[20:24])
            netmask = socket.inet_ntoa(mask[20:24])
            try:
                prefix = bin(int(ipaddress.IPv4Address(netmask))).count("1")
            except ValueError:
                continue
            iface = _mk_iface(name, ip, prefix)
            if iface is not None:
                out.append(iface)
    finally:
        s.close()
    return out


def _ifaces_fallback() -> List[Iface]:
    ips: List[str] = []
    try:
        ips = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 9))
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    out: List[Iface] = []
    seen = set()
    for ip in ips:
        if ip in seen:
            continue
        seen.add(ip)
        iface = _mk_iface("net", ip, 24)
        if iface is not None:
            out.append(iface)
    return out


def list_interfaces() -> List[Iface]:
    """Up, non-loopback IPv4 interfaces with real prefix lengths."""
    ifaces: List[Iface] = []
    try:
        if sys.platform.startswith("win"):
            ifaces = _ifaces_windows()
        elif sys.platform.startswith("linux"):
            ifaces = _ifaces_linux()
    except Exception:
        ifaces = []
    dedup: List[Iface] = []
    seen: Set[Tuple[str, int]] = set()
    for i in ifaces:
        key = (i.ip, i.prefix)
        if key not in seen:
            seen.add(key)
            dedup.append(i)
    if not dedup:
        dedup = _ifaces_fallback()
    return dedup


# --------------------------------------------------------------- scope syntax
MAX_SWEEP_HOSTS = 65536          # /16 upper bound


def _split_host_range(token: str) -> Optional[Tuple[int, int]]:
    """'a.b.c.d-e' or 'a.b.c.d-x.y.z.w' -> inclusive int range."""
    if "-" not in token:
        return None
    left, _, right = token.partition("-")
    try:
        start = int(ipaddress.IPv4Address(left.strip()))
    except ValueError:
        return None
    right = right.strip()
    try:
        if "." in right:
            end = int(ipaddress.IPv4Address(right))
        else:
            v = int(right)
            if not 0 <= v <= 255:
                return None
            end = (start & 0xFFFFFF00) | v
    except ValueError:
        return None
    if end < start:
        return None
    return start, end


def _expand_net(net: ipaddress.IPv4Network, limit: int) -> List[str]:
    hosts = net.num_addresses
    if hosts <= 2:
        return []
    # skip network + broadcast address
    count = hosts - 2
    if count > limit:
        raise ValueError("range too large (max /16)")
    first = int(net.network_address) + 1
    return [str(ipaddress.IPv4Address(first + i)) for i in range(count)]


def parse_scope(scope: str, ifaces: Optional[Sequence[Iface]] = None,
                limit: int = MAX_SWEEP_HOSTS) -> List[str]:
    """Turn a scope string into a de-duplicated list of target IPv4 strings."""
    text = (scope or "").strip()
    if ifaces is None:
        ifaces = list_interfaces()
    local_ips = {i.ip for i in ifaces}
    targets: List[str] = []
    seen: Set[str] = set()

    def add_many(ips: Iterable[str]) -> None:
        for ip in ips:
            if ip in seen or ip in local_ips:
                continue
            seen.add(ip)
            targets.append(ip)

    def add_net(net: ipaddress.IPv4Network) -> None:
        add_many(_expand_net(net, limit))

    if not text or text.lower() == "auto":
        for i in ifaces:
            if i.prefix >= 24:
                net = ipaddress.IPv4Network("%s/%d" % (i.ip, i.prefix), strict=False)
                add_net(net)
            elif i.prefix >= 16:
                # wide subnet (/16../23): sweep the local /24 around this host
                octets = i.ip.split(".")
                add_net(ipaddress.IPv4Network("%s.%s.%s.0/24" % (octets[0], octets[1], octets[2]),
                                              strict=False))
        return targets

    for raw in text.replace(";", ",").split(","):
        token = raw.strip()
        if not token:
            continue
        if token.endswith(".*"):
            token = token[:-1] + "0/24"
        if "/" in token:
            try:
                net = ipaddress.IPv4Network(token, strict=False)
            except ValueError:
                raise ValueError("bad CIDR: %s" % token)
            if net.prefixlen < 16:
                raise ValueError("CIDR wider than /16: %s" % token)
            add_net(net)
            continue
        rng = _split_host_range(token)
        if rng is not None:
            if rng[1] - rng[0] + 1 > limit:
                raise ValueError("range too large (max %d hosts)" % limit)
            add_many(str(ipaddress.IPv4Address(v)) for v in range(rng[0], rng[1] + 1))
            continue
        try:
            ip = str(ipaddress.IPv4Address(token))
        except ValueError:
            raise ValueError("bad scope token: %s" % token)
        add_many([ip])
    return targets


# --------------------------------------------------------------- sweep scanner
class SweepScanner(threading.Thread):
    """Periodically unicast-PING every host in the configured scope.

    `send_target(ip)` is called from worker threads; it must be thread-safe.
    """

    def __init__(self, send_target: Callable[[str], None],
                 scope_provider: Callable[[], str],
                 log: Callable[[str, str], None],
                 workers: int = 8, rate: float = 2000.0, port: int = 42010,
                 scope_interval: str = "auto"):
        super().__init__(name="lan-sweep", daemon=True)
        self._send_target = send_target
        self._scope_provider = scope_provider
        self._log = log
        self._workers_n = max(1, min(16, workers))
        self._port = port
        # per-worker pacing: total rate / workers packets per second each
        self._delay = self._workers_n / max(200.0, rate)
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._cond = threading.Condition()
        self._chunks: List[List[str]] = []
        self._pass_id = 0
        self._remaining = 0
        self._last_sig: Optional[Tuple] = None
        self._last_error = ""
        self._threads: List[threading.Thread] = []

    # -------- control
    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()
        with self._cond:
            self._cond.notify_all()

    # -------- worker
    def _worker(self, index: int) -> None:
        seen_pass = 0
        while not self._stop.is_set():
            with self._cond:
                while not self._stop.is_set() and (self._pass_id == seen_pass or len(self._chunks) <= index):
                    self._cond.wait(0.25)
                if self._stop.is_set():
                    return
                seen_pass = self._pass_id
                chunk = self._chunks[index]
            for ip in chunk:
                if self._stop.is_set() or self._pass_id != seen_pass:
                    break
                try:
                    self._send_target(ip)
                except Exception:
                    pass
                if self._delay > 0:
                    time.sleep(self._delay)
            with self._cond:
                if seen_pass == self._pass_id:
                    self._remaining -= 1
                    if self._remaining <= 0:
                        self._cond.notify_all()

    # -------- producer
    def _build(self) -> List[str]:
        ifaces = list_interfaces()
        return parse_scope(self._scope_provider(), ifaces)

    def run(self) -> None:
        for idx in range(self._workers_n):
            t = threading.Thread(target=self._worker, args=(idx,), name="sweep-%d" % idx, daemon=True)
            t.start()
            self._threads.append(t)
        while not self._stop.is_set():
            scope = ""
            try:
                scope = self._scope_provider()
                targets = self._build()
                self._last_error = ""
            except ValueError as exc:
                targets = []
                msg = str(exc)
                if msg != self._last_error:
                    self._last_error = msg
                    self._log("WARN", "Scan scope ignored: %s" % msg)
            except Exception as exc:
                targets = []
                self._last_error = ""
                self._log("WARN", "Scan failed: %s" % exc)
            if targets:
                sig = (scope, len(targets), targets[0], targets[-1])
                if sig != self._last_sig:
                    self._last_sig = sig
                    self._log("INFO", "Sweep %s: %d hosts (%s .. %s), %d threads" % (
                        scope.strip() or "auto", len(targets), targets[0], targets[-1],
                        self._workers_n))
                chunks: List[List[str]] = [[] for _ in range(self._workers_n)]
                for i, ip in enumerate(targets):
                    chunks[i % self._workers_n].append(ip)
                with self._cond:
                    self._chunks = chunks
                    self._remaining = self._workers_n
                    self._pass_id += 1
                    self._cond.notify_all()
                    # wait for pass completion, new wake or stop
                    deadline = time.monotonic() + len(targets) * self._delay + 2.0
                    while self._remaining > 0 and not self._stop.is_set() and not self._wake.is_set():
                        left = deadline - time.monotonic()
                        if left <= 0:
                            break
                        self._cond.wait(min(0.25, left))
            # keep Wi-Fi quiet between sweeps: 5 s for local /24s, 10 s for wide ranges
            pause = 10.0 if len(targets) > 2000 else 5.0
            self._wake.wait(pause)
            self._wake.clear()
