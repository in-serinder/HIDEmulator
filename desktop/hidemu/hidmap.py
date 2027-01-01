"""Key mapping to USB HID usage IDs (keyboard page 0x07)."""
from __future__ import annotations

from typing import Optional, Tuple

MOD_LCTRL = 0x01
MOD_LSHIFT = 0x02
MOD_LALT = 0x04
MOD_LGUI = 0x08
MOD_RCTRL = 0x10
MOD_RSHIFT = 0x20
MOD_RALT = 0x40
MOD_RGUI = 0x80

# HID usages
U_ENTER = 0x28
U_ESC = 0x29
U_BACKSPACE = 0x2A
U_TAB = 0x2B
U_SPACE = 0x2C
U_CAPS = 0x39
U_F1 = 0x3A
U_PRTSC = 0x46
U_SCROLL = 0x47
U_PAUSE = 0x48
U_INSERT = 0x49
U_HOME = 0x4A
U_PGUP = 0x4B
U_DELETE = 0x4C
U_END = 0x4D
U_PGDN = 0x4E
U_RIGHT = 0x4F
U_LEFT = 0x50
U_DOWN = 0x51
U_UP = 0x52
U_NUMLOCK = 0x53
U_MENU = 0x65

# name (pynput Key.name) -> (usage, modifier_bit)
SPECIAL = {
    "space": (U_SPACE, 0),
    "enter": (U_ENTER, 0),
    "tab": (U_TAB, 0),
    "backspace": (U_BACKSPACE, 0),
    "esc": (U_ESC, 0),
    "delete": (U_DELETE, 0),
    "insert": (U_INSERT, 0),
    "home": (U_HOME, 0),
    "end": (U_END, 0),
    "page_up": (U_PGUP, 0),
    "page_down": (U_PGDN, 0),
    "up": (U_UP, 0),
    "down": (U_DOWN, 0),
    "left": (U_LEFT, 0),
    "right": (U_RIGHT, 0),
    "caps_lock": (U_CAPS, 0),
    "num_lock": (U_NUMLOCK, 0),
    "scroll_lock": (U_SCROLL, 0),
    "pause": (U_PAUSE, 0),
    "print_screen": (U_PRTSC, 0),
    "menu": (U_MENU, 0),
    "shift": (0, MOD_LSHIFT),
    "shift_l": (0, MOD_LSHIFT),
    "shift_r": (0, MOD_RSHIFT),
    "ctrl": (0, MOD_LCTRL),
    "ctrl_l": (0, MOD_LCTRL),
    "ctrl_r": (0, MOD_RCTRL),
    "alt": (0, MOD_LALT),
    "alt_l": (0, MOD_LALT),
    "alt_r": (0, MOD_RALT),
    "alt_gr": (0, MOD_RALT),
    "cmd": (0, MOD_LGUI),
    "cmd_l": (0, MOD_LGUI),
    "cmd_r": (0, MOD_RGUI),
}

# character -> (usage, needs_shift)
CHAR_MAP = {}
for _i in range(26):
    CHAR_MAP[chr(ord("a") + _i)] = (0x04 + _i, False)
    CHAR_MAP[chr(ord("A") + _i)] = (0x04 + _i, True)
for _i, _ch in enumerate("1234567890"):
    CHAR_MAP[_ch] = (0x1E + _i, False)
CHAR_MAP.update({
    "!": (0x1E, True), "@": (0x1F, True), "#": (0x20, True), "$": (0x21, True),
    "%": (0x22, True), "^": (0x23, True), "&": (0x24, True), "*": (0x25, True),
    "(": (0x26, True), ")": (0x27, True),
    "-": (0x2D, False), "_": (0x2D, True),
    "=": (0x2E, False), "+": (0x2E, True),
    "[": (0x2F, False), "{": (0x2F, True),
    "]": (0x30, False), "}": (0x30, True),
    "\\": (0x31, False), "|": (0x31, True),
    ";": (0x33, False), ":": (0x33, True),
    "'": (0x34, False), '"': (0x34, True),
    "`": (0x35, False), "~": (0x35, True),
    ",": (0x36, False), "<": (0x36, True),
    ".": (0x37, False), ">": (0x37, True),
    "/": (0x38, False), "?": (0x38, True),
    " ": (U_SPACE, False),
    "\n": (U_ENTER, False), "\r": (U_ENTER, False), "\t": (U_TAB, False),
    "\b": (U_BACKSPACE, False), "\x1b": (U_ESC, False),
})

# Windows virtual-key fallback
_VK_SPECIAL = {
    0x08: U_BACKSPACE, 0x09: U_TAB, 0x0D: U_ENTER, 0x13: U_PAUSE, 0x14: U_CAPS,
    0x1B: U_ESC, 0x20: U_SPACE, 0x21: U_PGUP, 0x22: U_PGDN, 0x23: U_END,
    0x24: U_HOME, 0x25: U_LEFT, 0x26: U_UP, 0x27: U_RIGHT, 0x28: U_DOWN,
    0x2C: U_PRTSC, 0x2D: U_INSERT, 0x2E: U_DELETE, 0x5D: U_MENU,
    0x90: U_NUMLOCK, 0x91: U_SCROLL,
}
_VK_PUNCT = {
    0xBA: (0x33, False), 0xBB: (0x2E, False), 0xBC: (0x36, False), 0xBD: (0x2D, False),
    0xBE: (0x37, False), 0xBF: (0x38, False), 0xC0: (0x35, False),
    0xDB: (0x2F, False), 0xDC: (0x31, False), 0xDD: (0x30, False), 0xDE: (0x34, False),
}
_VK_NUMPAD = {0x60: 0x62, 0x61: 0x59, 0x62: 0x5A, 0x63: 0x5B, 0x64: 0x5C,
              0x65: 0x5D, 0x66: 0x5E, 0x67: 0x5F, 0x68: 0x60, 0x69: 0x61}
_VK_MODS = {0xA0: MOD_LSHIFT, 0xA1: MOD_RSHIFT, 0xA2: MOD_LCTRL, 0xA3: MOD_RCTRL,
            0xA4: MOD_LALT, 0xA5: MOD_RALT, 0x5B: MOD_LGUI, 0x5C: MOD_RGUI}


def _f_usage(n: int) -> int:
    if 1 <= n <= 12:
        return 0x3A + (n - 1)
    if 13 <= n <= 24:
        return 0x68 + (n - 13)
    return 0


def resolve(key) -> Optional[Tuple[str, int, int, bool]]:
    """Resolve a pynput key to (token, usage, mod_bit, needs_shift).

    token is a stable identity for the physical key. Returns None if the key
    cannot be represented on a US HID keyboard.
    """
    name = getattr(key, "name", None)
    if name is not None and hasattr(key, "value") and not hasattr(key, "char"):
        if name in SPECIAL:
            usage, mod = SPECIAL[name]
            return ("k", name), usage, mod, False
        if name.startswith("f") and name[1:].isdigit():
            u = _f_usage(int(name[1:]))
            if u:
                return ("k", name), u, 0, False
        return None

    char = getattr(key, "char", None)
    vk = getattr(key, "vk", None)

    if isinstance(char, str) and len(char) == 1 and char in CHAR_MAP:
        usage, shift = CHAR_MAP[char]
        base = char.lower() if char.isalpha() else char
        if char.isalpha():
            token = ("u", usage)
        else:
            # shifted / unshifted punctuation share the same physical key token
            token = ("vk", vk) if vk else ("u", usage)
        return token, usage, 0, shift

    if isinstance(vk, int):
        if vk in _VK_MODS:
            return ("vk", vk), 0, _VK_MODS[vk], False
        if 0x41 <= vk <= 0x5A:
            return ("vk", vk), 0x04 + (vk - 0x41), 0, False
        if 0x30 <= vk <= 0x39:
            return ("vk", vk), 0x1E + (vk - 0x30), 0, False
        if 0x70 <= vk <= 0x87:
            u = _f_usage(vk - 0x70 + 1)
            if u:
                return ("vk", vk), u, 0, False
        if vk in _VK_SPECIAL:
            return ("vk", vk), _VK_SPECIAL[vk], 0, False
        if vk in _VK_PUNCT:
            u, sh = _VK_PUNCT[vk]
            return ("vk", vk), u, 0, sh
        if vk in _VK_NUMPAD:
            return ("vk", vk), _VK_NUMPAD[vk], 0, False
    return None


def report_for_text(text: str):
    """Yield 8-byte keyboard reports to type a plain ASCII string."""
    for ch in text:
        if ch not in CHAR_MAP:
            continue
        usage, shift = CHAR_MAP[ch]
        mod = MOD_LSHIFT if shift else 0
        if usage == U_ENTER or usage == U_TAB:
            yield bytes([0, 0, usage, 0, 0, 0, 0, 0])
        else:
            yield bytes([mod, 0, usage, 0, 0, 0, 0, 0])
        yield bytes([0, 0, 0, 0, 0, 0, 0, 0])
