"""Global keyboard / mouse capture using pynput (passive hooks)."""
from __future__ import annotations

import sys
import threading
from typing import Callable, Dict, List, Optional, Tuple

from . import hidmap


class _WinKeyShield:
    """Win32 helper: is the mouse cursor over our control window?

    Used to decide whether keyboard events should be swallowed before the
    local OS / other applications see them (Win key, Alt+Tab, Alt+F4, global
    hotkeys...).  pynput still receives every event, so the remote device
    keeps getting the full keyboard stream while the local session is shielded.
    """

    def __init__(self):
        self.ok = False
        self._ctypes = None
        self._wintypes = None
        self._user32 = None
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
            u.GetCursorPos.restype = wintypes.BOOL
            u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            u.GetWindowRect.restype = wintypes.BOOL
            u.WindowFromPoint.argtypes = [wintypes.POINT]
            u.WindowFromPoint.restype = wintypes.HWND
            u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            u.GetAncestor.restype = wintypes.HWND
            u.IsWindow.argtypes = [wintypes.HWND]
            u.IsWindow.restype = wintypes.BOOL
            u.IsWindowVisible.argtypes = [wintypes.HWND]
            u.IsWindowVisible.restype = wintypes.BOOL
            u.IsIconic.argtypes = [wintypes.HWND]
            u.IsIconic.restype = wintypes.BOOL
            self._ctypes = ctypes
            self._wintypes = wintypes
            self._user32 = u
            self.ok = True
        except Exception:
            self.ok = False

    def cursor_over(self, hwnd: int) -> bool:
        if not self.ok or not hwnd:
            return False
        ctypes = self._ctypes
        wintypes = self._wintypes
        u = self._user32
        try:
            if not u.IsWindow(hwnd) or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
                return False
            pt = wintypes.POINT()
            if not u.GetCursorPos(ctypes.byref(pt)):
                return False
            rc = wintypes.RECT()
            if not u.GetWindowRect(hwnd, ctypes.byref(rc)):
                return False
            if not (rc.left <= pt.x < rc.right and rc.top <= pt.y < rc.bottom):
                return False
            # another top-level window may cover our rectangle at this point
            h = u.WindowFromPoint(pt)
            if h:
                root = u.GetAncestor(h, 2)  # GA_ROOT
                if root and int(root) != int(hwnd):
                    return False
            return True
        except Exception:
            return False

_MOD_LABELS = [
    (hidmap.MOD_LCTRL, "Ctrl"), (hidmap.MOD_LSHIFT, "Shift"),
    (hidmap.MOD_LALT, "Alt"), (hidmap.MOD_LGUI, "Win"),
    (hidmap.MOD_RCTRL, "RCtrl"), (hidmap.MOD_RSHIFT, "RShift"),
    (hidmap.MOD_RALT, "RAlt"), (hidmap.MOD_RGUI, "RWin"),
]

# usage -> printable label for the input log
_USAGE_LABELS: Dict[int, str] = {}
for _ch, (_u, _sh) in hidmap.CHAR_MAP.items():
    if _ch.isalpha() or _ch.isdigit():
        _USAGE_LABELS.setdefault(_u, _ch.upper())
_USAGE_LABELS.update({
    hidmap.U_ENTER: "Enter", hidmap.U_ESC: "Esc", hidmap.U_BACKSPACE: "Backspace",
    hidmap.U_TAB: "Tab", hidmap.U_SPACE: "Space", hidmap.U_CAPS: "CapsLock",
    hidmap.U_PRTSC: "PrtSc", hidmap.U_SCROLL: "ScrollLock", hidmap.U_PAUSE: "Pause",
    hidmap.U_INSERT: "Insert", hidmap.U_HOME: "Home", hidmap.U_PGUP: "PgUp",
    hidmap.U_DELETE: "Delete", hidmap.U_END: "End", hidmap.U_PGDN: "PgDn",
    hidmap.U_RIGHT: "Right", hidmap.U_LEFT: "Left", hidmap.U_DOWN: "Down",
    hidmap.U_UP: "Up", hidmap.U_NUMLOCK: "NumLock", hidmap.U_MENU: "Menu",
})
for _i in range(1, 25):
    _USAGE_LABELS[0x3A + _i - 1 if _i <= 12 else 0x68 + (_i - 13)] = "F%d" % _i
for _u, _n in {0x2D: "-", 0x2E: "=", 0x2F: "[", 0x30: "]", 0x31: "\\", 0x33: ";",
               0x34: "'", 0x35: "`", 0x36: ",", 0x37: ".", 0x38: "/"}.items():
    _USAGE_LABELS.setdefault(_u, _n)


def usage_label(usage: int) -> str:
    return _USAGE_LABELS.get(usage, "0x%02X" % usage)


def report_text(report: bytes) -> str:
    mods = [name for bit, name in _MOD_LABELS if report[0] & bit]
    keys = [usage_label(k) for k in report[2:8] if k]
    parts = mods + keys
    return "+".join(parts) if parts else "release"


class InputCapture:
    """Passive global capture. Callbacks are invoked from pynput threads."""

    def __init__(self, on_kb: Callable[[bytes], None],
                 on_move: Callable[[int, int], None],
                 on_buttons: Callable[[int], None],
                 on_wheel: Callable[[int], None],
                 on_panic: Callable[[], None],
                 on_log: Callable[[str, str], None]):
        self.on_kb = on_kb
        self.on_move = on_move
        self.on_buttons = on_buttons
        self.on_wheel = on_wheel
        self.on_panic = on_panic
        self.on_log = on_log

        self.sensitivity = 1.0
        self.invert_scroll = False

        self.enabled = False
        self._lock = threading.RLock()
        self._mods: Dict[Tuple, int] = {}                 # token -> mod bit
        self._keys: Dict[Tuple, Tuple[int, bool]] = {}    # token -> (usage, needs_shift)
        self._blocked: set = set()
        self._unknown: set = set()

        self._last_pos: Optional[Tuple[int, int]] = None
        self._frac_x = 0.0
        self._frac_y = 0.0
        self._buttons = 0

        self._kb_listener = None
        self._ms_listener = None
        self._guard_hwnd = 0
        self._shield = _WinKeyShield()

    # ------------------------------------------------------------------ public
    @property
    def buttons(self) -> int:
        return self._buttons

    def set_guard_window(self, hwnd: int) -> None:
        """Window whose area shields the local keyboard while capturing."""
        self._guard_hwnd = int(hwnd or 0)

    def _kb_event_filter(self, msg, data):
        # Called by pynput on every low-level keyboard event *before* it is
        # posted to the listener queue.  We only decide here whether pynput
        # should return 1 (block local delivery); callbacks still run.
        try:
            block = False
            if self.enabled and self._guard_hwnd:
                block = self._shield.cursor_over(self._guard_hwnd)
            lst = self._kb_listener
            if lst is not None:
                lst._suppress = bool(block)
        except Exception:
            pass
        return True

    def start(self) -> None:
        from pynput import keyboard, mouse  # imported lazily (optional dependency)
        with self._lock:
            if self.enabled:
                return
            self._reset_state()
            self.enabled = True
        if self._kb_listener is None:
            kw = {}
            if sys.platform == "win32":
                # platform options are prefixed; win32 Listener reads "event_filter"
                kw["win32_event_filter"] = self._kb_event_filter
            self._kb_listener = keyboard.Listener(
                on_press=self._kb_press, on_release=self._kb_release, **kw)
            self._kb_listener.daemon = True
            self._kb_listener.start()
        if self._ms_listener is None:
            self._ms_listener = mouse.Listener(
                on_move=self._ms_move, on_click=self._ms_click, on_scroll=self._ms_scroll)
            self._ms_listener.daemon = True
            self._ms_listener.start()

    def stop(self) -> None:
        with self._lock:
            was = self.enabled
            self.enabled = False
            self._reset_state()
        if was:
            self.on_kb(bytes(8))
            self.on_buttons(0)
        if self._kb_listener is not None:
            try:
                self._kb_listener._suppress = False
            except Exception:
                pass
        for lst in (self._kb_listener, self._ms_listener):
            if lst is not None:
                try:
                    lst.stop()
                except Exception:
                    pass
        self._kb_listener = None
        self._ms_listener = None

    # ------------------------------------------------------------------ keyboard
    def _reset_state(self) -> None:
        self._mods.clear()
        self._keys.clear()
        self._blocked.clear()
        self._last_pos = None
        self._frac_x = 0.0
        self._frac_y = 0.0
        self._buttons = 0

    def _mod_byte(self) -> int:
        m = 0
        for bit in self._mods.values():
            m |= bit
        return m

    def _build_report(self) -> bytes:
        mod = self._mod_byte()
        keys: List[int] = []
        auto_shift = False
        for usage, needs_shift in self._keys.values():
            if len(keys) < 6:
                keys.append(usage)
            if needs_shift:
                auto_shift = True
        if auto_shift:
            mod |= hidmap.MOD_LSHIFT
        return bytes([mod, 0] + keys + [0] * (6 - len(keys)))

    def _emit_kb(self) -> None:
        report = self._build_report()
        self.on_kb(report)
        self.on_log("IN", "KB %s" % report_text(report))

    def _kb_press(self, key) -> None:
        with self._lock:
            if not self.enabled:
                return
            r = hidmap.resolve(key)
            if r is None:
                try:
                    ident = str(key)
                    if ident not in self._unknown:
                        self._unknown.add(ident)
                        self.on_log("WARN", "Unmapped key ignored: %s" % ident)
                except Exception:
                    pass
                return
            token, usage, mod, needs_shift = r
            if mod:
                if token in self._mods:
                    return
                self._mods[token] = mod
                self._emit_kb()
                return
            # release hotkey: Ctrl + Alt + F12 -> panic (not forwarded)
            if token == ("k", "f12"):
                m = self._mod_byte()
                if (m & (hidmap.MOD_LCTRL | hidmap.MOD_RCTRL)) and \
                        (m & (hidmap.MOD_LALT | hidmap.MOD_RALT)):
                    self.on_log("INFO", "Release hotkey triggered")
                    threading.Thread(target=self.on_panic, daemon=True).start()
                    return
            if token in self._keys or token in self._blocked:
                return
            if len(self._keys) >= 6:
                self._blocked.add(token)
                return
            self._keys[token] = (usage, needs_shift)
            self._emit_kb()

    def _kb_release(self, key) -> None:
        with self._lock:
            if not self.enabled:
                return
            r = hidmap.resolve(key)
            if r is None:
                return
            token, usage, mod, needs_shift = r
            if mod:
                if token not in self._mods:
                    return
                del self._mods[token]
                self._emit_kb()
                return
            if token in self._blocked:
                self._blocked.discard(token)
                return
            if token not in self._keys:
                return
            del self._keys[token]
            self._emit_kb()

    # --------------------------------------------------------------------- mouse
    def _ms_move(self, x: int, y: int) -> None:
        with self._lock:
            if not self.enabled:
                return
            if self._last_pos is None:
                self._last_pos = (x, y)
                return
            dx = x - self._last_pos[0]
            dy = y - self._last_pos[1]
            self._last_pos = (x, y)
            if dx == 0 and dy == 0:
                return
            self._frac_x += dx * self.sensitivity
            self._frac_y += dy * self.sensitivity
            ix = int(self._frac_x)
            iy = int(self._frac_y)
            self._frac_x -= ix
            self._frac_y -= iy
            if ix or iy:
                self.on_move(ix, iy)

    def _ms_click(self, x, y, button, pressed) -> None:
        from pynput.mouse import Button
        bit = {Button.left: 0x01, Button.right: 0x02, Button.middle: 0x04}.get(button)
        if bit is None:
            return
        with self._lock:
            if not self.enabled:
                return
            if pressed:
                self._buttons |= bit
            else:
                self._buttons &= ~bit
            self.on_buttons(self._buttons)
            self.on_log("IN", "%s %s" % (
                {0x01: "LMB", 0x02: "RMB", 0x04: "MMB"}[bit], "down" if pressed else "up"))

    def _ms_scroll(self, x, y, dx, dy) -> None:
        with self._lock:
            if not self.enabled or dy == 0:
                return
            wheel = -dy if self.invert_scroll else dy
            self.on_wheel(wheel)
            self.on_log("IN", "WHEEL %+d" % wheel)
