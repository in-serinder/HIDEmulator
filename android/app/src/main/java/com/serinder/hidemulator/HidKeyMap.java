package com.serinder.hidemulator;

import android.view.KeyEvent;

/** Android key codes to USB HID usage IDs. */
public final class HidKeyMap {
    public static final int MOD_LCTRL = 0x01;
    public static final int MOD_LSHIFT = 0x02;
    public static final int MOD_LALT = 0x04;
    public static final int MOD_LGUI = 0x08;
    public static final int MOD_RCTRL = 0x10;
    public static final int MOD_RSHIFT = 0x20;
    public static final int MOD_RALT = 0x40;
    public static final int MOD_RGUI = 0x80;

    private HidKeyMap() {
    }

    /** Returns {usage, modifierBit}; usage 0 means modifier key only. Null if unmapped. */
    public static int[] map(int keyCode) {
        if (keyCode >= KeyEvent.KEYCODE_A && keyCode <= KeyEvent.KEYCODE_Z) {
            return new int[]{0x04 + (keyCode - KeyEvent.KEYCODE_A), 0};
        }
        if (keyCode >= KeyEvent.KEYCODE_0 && keyCode <= KeyEvent.KEYCODE_9) {
            return new int[]{0x1E + (keyCode - KeyEvent.KEYCODE_0), 0};
        }
        if (keyCode >= KeyEvent.KEYCODE_F1 && keyCode <= KeyEvent.KEYCODE_F12) {
            return new int[]{0x3A + (keyCode - KeyEvent.KEYCODE_F1), 0};
        }
        switch (keyCode) {
            case KeyEvent.KEYCODE_SPACE: return new int[]{0x2C, 0};
            case KeyEvent.KEYCODE_ENTER: return new int[]{0x28, 0};
            case KeyEvent.KEYCODE_DEL: return new int[]{0x2A, 0};
            case KeyEvent.KEYCODE_TAB: return new int[]{0x2B, 0};
            case KeyEvent.KEYCODE_ESCAPE: return new int[]{0x29, 0};
            case KeyEvent.KEYCODE_DPAD_UP: return new int[]{0x52, 0};
            case KeyEvent.KEYCODE_DPAD_DOWN: return new int[]{0x51, 0};
            case KeyEvent.KEYCODE_DPAD_LEFT: return new int[]{0x50, 0};
            case KeyEvent.KEYCODE_DPAD_RIGHT: return new int[]{0x4F, 0};
            case KeyEvent.KEYCODE_MOVE_HOME: return new int[]{0x4A, 0};
            case KeyEvent.KEYCODE_MOVE_END: return new int[]{0x4D, 0};
            case KeyEvent.KEYCODE_PAGE_UP: return new int[]{0x4B, 0};
            case KeyEvent.KEYCODE_PAGE_DOWN: return new int[]{0x4E, 0};
            case KeyEvent.KEYCODE_FORWARD_DEL: return new int[]{0x4C, 0};
            case KeyEvent.KEYCODE_INSERT: return new int[]{0x49, 0};
            case KeyEvent.KEYCODE_MINUS: return new int[]{0x2D, 0};
            case KeyEvent.KEYCODE_EQUALS: return new int[]{0x2E, 0};
            case KeyEvent.KEYCODE_LEFT_BRACKET: return new int[]{0x2F, 0};
            case KeyEvent.KEYCODE_RIGHT_BRACKET: return new int[]{0x30, 0};
            case KeyEvent.KEYCODE_BACKSLASH: return new int[]{0x31, 0};
            case KeyEvent.KEYCODE_SEMICOLON: return new int[]{0x33, 0};
            case KeyEvent.KEYCODE_APOSTROPHE: return new int[]{0x34, 0};
            case KeyEvent.KEYCODE_SLASH: return new int[]{0x38, 0};
            case KeyEvent.KEYCODE_COMMA: return new int[]{0x36, 0};
            case KeyEvent.KEYCODE_PERIOD: return new int[]{0x37, 0};
            case KeyEvent.KEYCODE_GRAVE: return new int[]{0x35, 0};
            case KeyEvent.KEYCODE_SHIFT_LEFT: return new int[]{0, MOD_LSHIFT};
            case KeyEvent.KEYCODE_SHIFT_RIGHT: return new int[]{0, MOD_RSHIFT};
            case KeyEvent.KEYCODE_CTRL_LEFT: return new int[]{0, MOD_LCTRL};
            case KeyEvent.KEYCODE_CTRL_RIGHT: return new int[]{0, MOD_RCTRL};
            case KeyEvent.KEYCODE_ALT_LEFT: return new int[]{0, MOD_LALT};
            case KeyEvent.KEYCODE_ALT_RIGHT: return new int[]{0, MOD_RALT};
            case KeyEvent.KEYCODE_META_LEFT: return new int[]{0, MOD_LGUI};
            case KeyEvent.KEYCODE_META_RIGHT: return new int[]{0, MOD_RGUI};
            default: return null;
        }
    }

    public static String usageLabel(int usage) {
        if (usage >= 0x04 && usage <= 0x1D) return String.valueOf((char) ('A' + usage - 0x04));
        if (usage >= 0x1E && usage <= 0x27) {
            int d = usage - 0x1E;
            return String.valueOf((char) ('1' + d));
        }
        if (usage >= 0x3A && usage <= 0x45) return "F" + (usage - 0x3A + 1);
        switch (usage) {
            case 0x28: return "Enter";
            case 0x29: return "Esc";
            case 0x2A: return "Backspace";
            case 0x2B: return "Tab";
            case 0x2C: return "Space";
            case 0x2D: return "-";
            case 0x2E: return "=";
            case 0x2F: return "[";
            case 0x30: return "]";
            case 0x31: return "\\";
            case 0x33: return ";";
            case 0x34: return "'";
            case 0x35: return "`";
            case 0x36: return ",";
            case 0x37: return ".";
            case 0x38: return "/";
            case 0x39: return "CapsLock";
            case 0x46: return "PrtSc";
            case 0x47: return "ScrollLock";
            case 0x48: return "Pause";
            case 0x49: return "Insert";
            case 0x4A: return "Home";
            case 0x4B: return "PgUp";
            case 0x4C: return "Delete";
            case 0x4D: return "End";
            case 0x4E: return "PgDn";
            case 0x4F: return "Right";
            case 0x50: return "Left";
            case 0x51: return "Down";
            case 0x52: return "Up";
            case 0x53: return "NumLock";
            case 0x65: return "Menu";
            default: return String.format("0x%02X", usage);
        }
    }
}
