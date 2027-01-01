package com.serinder.hidemulator;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;

/** HDL v1 wire protocol (see docs/PROTOCOL.md). */
public final class Protocol {
    public static final int PORT = 42010;

    public static final int T_PING = 0x01;
    public static final int T_CLAIM = 0x02;
    public static final int T_RELEASE = 0x03;
    public static final int T_HEARTBEAT = 0x04;
    public static final int T_SET_MODE = 0x05;
    public static final int T_SET_CONFIG = 0x06;
    public static final int T_REBOOT = 0x07;
    public static final int T_FACTORY = 0x08;
    public static final int T_RELEASE_ALL = 0x09;
    public static final int T_INFO = 0x0A;
    public static final int T_KB_REPORT = 0x10;
    public static final int T_MS_REL = 0x20;
    public static final int T_MS_ABS = 0x21;
    public static final int T_CUSTOM_HID = 0x30;
    public static final int T_ACK = 0x80;

    public static final int C_OK = 0;
    public static final int C_BUSY = 1;
    public static final int C_NOT_OWNER = 2;
    public static final int C_BAD_CRC = 3;
    public static final int C_BAD_LEN = 4;
    public static final int C_BAD_MODE = 5;
    public static final int C_BAD_PARAM = 6;
    public static final int C_UNSUPPORTED = 7;
    public static final int C_NOT_READY = 8;

    public static final int MODE_FULL = 0;
    public static final int MODE_KEYBOARD = 1;
    public static final int MODE_COMBO = 2;
    public static final int MODE_CUSTOM = 3;

    private Protocol() {
    }

    public static String typeName(int t) {
        switch (t) {
            case T_PING: return "PING";
            case T_CLAIM: return "CLAIM";
            case T_RELEASE: return "RELEASE";
            case T_HEARTBEAT: return "HEARTBEAT";
            case T_SET_MODE: return "SET_MODE";
            case T_SET_CONFIG: return "SET_CONFIG";
            case T_REBOOT: return "REBOOT";
            case T_FACTORY: return "FACTORY_RESET";
            case T_RELEASE_ALL: return "RELEASE_ALL";
            case T_INFO: return "INFO";
            case T_KB_REPORT: return "KB";
            case T_MS_REL: return "MS_REL";
            case T_MS_ABS: return "MS_ABS";
            case T_CUSTOM_HID: return "CUSTOM_HID";
            case T_ACK: return "ACK";
            default: return String.format("0x%02X", t);
        }
    }

    public static String codeName(int c) {
        switch (c) {
            case C_OK: return "OK";
            case C_BUSY: return "BUSY";
            case C_NOT_OWNER: return "NOT_OWNER";
            case C_BAD_CRC: return "BAD_CRC";
            case C_BAD_LEN: return "BAD_LEN";
            case C_BAD_MODE: return "BAD_MODE";
            case C_BAD_PARAM: return "BAD_PARAM";
            case C_UNSUPPORTED: return "UNSUPPORTED";
            case C_NOT_READY: return "NOT_READY";
            default: return "CODE_" + c;
        }
    }

    public static String modeName(int mode) {
        switch (mode) {
            case MODE_FULL: return "FULL";
            case MODE_KEYBOARD: return "KEYBOARD";
            case MODE_COMBO: return "COMBO";
            case MODE_CUSTOM: return "CUSTOM";
            default: return "?";
        }
    }

    public static String formatUid(int uid) {
        return String.format("%08X", uid);
    }

    /** CRC-16/CCITT-FALSE. */
    public static int crc16(byte[] data, int off, int len) {
        int crc = 0xFFFF;
        for (int i = 0; i < len; i++) {
            crc ^= (data[off + i] & 0xFF) << 8;
            for (int b = 0; b < 8; b++) {
                if ((crc & 0x8000) != 0) {
                    crc = ((crc << 1) ^ 0x1021) & 0xFFFF;
                } else {
                    crc = (crc << 1) & 0xFFFF;
                }
            }
        }
        return crc & 0xFFFF;
    }

    public static byte[] pack(int type, int seq, byte[] payload) {
        int len = payload == null ? 0 : payload.length;
        ByteBuffer bb = ByteBuffer.allocate(10 + len).order(ByteOrder.LITTLE_ENDIAN);
        bb.put((byte) 0x48);
        bb.put((byte) 0x44);
        bb.put((byte) 0x01);
        bb.put((byte) type);
        bb.putShort((short) (seq & 0xFFFF));
        bb.putShort((short) len);
        if (len > 0) bb.put(payload);
        byte[] out = bb.array();
        int crc = crc16(out, 2, 6 + len);
        out[8 + len] = (byte) (crc & 0xFF);
        out[9 + len] = (byte) ((crc >> 8) & 0xFF);
        return out;
    }

    public static final class Frame {
        public int type;
        public int seq;
        public byte[] payload;
    }

    /** Returns null when the datagram is not a valid frame. */
    public static Frame unpack(byte[] data, int n) {
        if (n < 10 || data[0] != 0x48 || data[1] != 0x44 || data[2] != 0x01) return null;
        int type = data[3] & 0xFF;
        int seq = (data[4] & 0xFF) | ((data[5] & 0xFF) << 8);
        int len = (data[6] & 0xFF) | ((data[7] & 0xFF) << 8);
        if (len > 1400 || n != 10 + len) return null;
        int crc = (data[8 + len] & 0xFF) | ((data[9 + len] & 0xFF) << 8);
        if (crc != crc16(data, 2, 6 + len)) return null;
        Frame f = new Frame();
        f.type = type;
        f.seq = seq;
        f.payload = new byte[len];
        System.arraycopy(data, 8, f.payload, 0, len);
        return f;
    }

    public static final class DeviceInfo {
        public int uid;
        public int port;
        public int mode;
        public int ctrl;
        public int fwMajor;
        public int fwMinor;
        public int uptime;
        public int rssi;
        public int txKb;
        public int txMs;
        public int dropped;
        public int crcErr;
        public int valErr;
        public int chipErr;
        public int pending;
        public int ownerIp;
        public int leaseMs;
        // optional extension (DeviceInfo >= 58 bytes): hostname note, 20 bytes zero padded
        public String host = "";
        // transport information
        public String ip = "";
        public float rttMs = -1f;
        public long lastSeen;

        public static DeviceInfo parse(byte[] d, int off, int len) {
            if (len < 38) return null;
            ByteBuffer bb = ByteBuffer.wrap(d, off, len).order(ByteOrder.LITTLE_ENDIAN);
            DeviceInfo i = new DeviceInfo();
            i.uid = bb.getInt();
            i.port = bb.getShort() & 0xFFFF;
            i.mode = bb.get() & 0xFF;
            i.ctrl = bb.get() & 0xFF;
            i.fwMajor = bb.get() & 0xFF;
            i.fwMinor = bb.get() & 0xFF;
            i.uptime = bb.getInt();
            i.rssi = bb.get();
            i.txKb = bb.getInt();
            i.txMs = bb.getInt();
            i.dropped = bb.getShort() & 0xFFFF;
            i.crcErr = bb.getShort() & 0xFFFF;
            i.valErr = bb.getShort() & 0xFFFF;
            i.chipErr = bb.getShort() & 0xFFFF;
            i.pending = bb.get() & 0xFF;
            i.ownerIp = bb.getInt();
            i.leaseMs = bb.getShort() & 0xFFFF;
            if (bb.remaining() >= 20) {
                byte[] hb = new byte[20];
                bb.get(hb);
                int hn = 0;
                while (hn < 20 && hb[hn] != 0) hn++;
                if (hn > 0) {
                    i.host = new String(hb, 0, hn, java.nio.charset.StandardCharsets.UTF_8);
                }
            }
            return i;
        }
    }
}
