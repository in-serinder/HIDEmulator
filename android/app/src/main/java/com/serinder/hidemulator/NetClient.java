package com.serinder.hidemulator;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.DhcpInfo;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.wifi.WifiManager;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketException;
import java.util.Collections;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.net.SocketTimeoutException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Random;
import java.util.Set;
import java.util.concurrent.LinkedBlockingQueue;

/** UDP transport: discovery, ownership lease, work modes and HID frame output. */
public class NetClient {

    public interface Listener {
        void onDevicesChanged();

        void onStateChanged();

        void onLog(String level, String text);

        void onControlLost(String reason);

        void onControlGained();
    }

    private static final long LEASE_MS = 5000;
    private static final long ONLINE_MS = 4500;

    private final Context appCtx;
    private final Listener listener;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Object lock = new Object();
    private final Object sendLock = new Object();

    private final LinkedHashMap<Integer, Protocol.DeviceInfo> devices = new LinkedHashMap<>();
    private final Set<Integer> onlineSet = new HashSet<>();
    private final List<String> manual = new ArrayList<>();
    private final List<String> broadcastAddrs = new ArrayList<>();
    private final List<String> sweepTargets = new ArrayList<>();
    private final List<String> sweepRanges = new ArrayList<>();
    private static final int SWEEP_LIMIT = 4096;
    private final AtomicBoolean sweeping = new AtomicBoolean(false);
    private volatile boolean sweepRequested = true;
    private ExecutorService sweepPool;
    private byte[] sweepFrame;
    private final Map<Integer, Long> pendingPings = new HashMap<>();
    private final Map<Integer, Long> pendingInfo = new HashMap<>();

    private volatile int targetUid = -1;
    private volatile String targetIp = null;
    private volatile int targetPort = Protocol.PORT;
    private volatile Protocol.DeviceInfo info = null;
    private volatile boolean controlled = false;
    private volatile long leaseDeadline = 0;
    private volatile int expectedMode = -1;

    public volatile int kbTx = 0;
    public volatile int msTx = 0;
    public volatile int rxPackets = 0;

    private int seq = new Random().nextInt(0x0FFF) + 1;
    private final int nonce = new Random().nextInt(0x7FFFFFFF) + 1;
    private final int pingNonce = new Random().nextInt(0x7FFFFFFF) + 1;

    // relative mouse coalescing
    private int pendBtn = 0;
    private int pendDx = 0, pendDy = 0, pendWheel = 0;
    private int sentBtn = 0;
    private boolean pendDirty = false;

    private volatile boolean running = false;
    private Thread thread;
    private volatile Thread netThread;
    private DatagramSocket sock;
    private final LinkedBlockingQueue<Outgoing> sendQueue = new LinkedBlockingQueue<>(1024);

    private static final class Outgoing {
        final String ip;
        final int port;
        final byte[] data;

        Outgoing(String ip, int port, byte[] data) {
            this.ip = ip;
            this.port = port;
            this.data = data;
        }
    }
    private WifiManager.MulticastLock mcastLock;
    private ConnectivityManager connMgr;
    private Network wifiNet;
    private volatile boolean forcePing = false;

    // seamless re-claim after lease loss (net thread only)
    private static final long RECLAIM_GRACE_MS = 3000;
    private static final long RECLAIM_RETRY_MS = 600;
    private boolean reclaiming = false;
    private long reclaimDeadline = 0;
    private long reclaimNext = 0;

    // send failure tracking for socket auto-rebind
    private int sendErrCount = 0;
    private long sendErrFirstAt = 0;
    private boolean sendErrHintShown = false;
    private final List<String> lanLocalIps = new ArrayList<>();

    public NetClient(Context ctx, Listener listener) {
        this.appCtx = ctx.getApplicationContext();
        this.listener = listener;
    }

    // ------------------------------------------------------------------ lifecycle
    public void start() {
        if (running) return;
        running = true;
        sweepPool = Executors.newFixedThreadPool(4);
        sweepFrame = Protocol.pack(Protocol.T_PING, 0,
                ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putInt(pingNonce).array());
        thread = new Thread(this::runLoop, "hid-net");
        thread.start();
    }

    public void stop() {
        running = false;
        DatagramSocket s = sock;
        if (s != null) s.close();
        if (thread != null) {
            try {
                thread.join(800);
            } catch (InterruptedException ignored) {
            }
        }
        if (sweepPool != null) {
            sweepPool.shutdownNow();
            sweepPool = null;
        }
        try {
            if (connMgr != null) connMgr.bindProcessToNetwork(null);
        } catch (Exception ignored) {
        }
        wifiNet = null;
        releaseMulticast();
    }

    /** WiFi (preferred) or Ethernet network, independent of the default (mobile) network. */
    private Network pickLanNetwork() {
        try {
            if (connMgr == null) {
                connMgr = (ConnectivityManager) appCtx.getSystemService(Context.CONNECTIVITY_SERVICE);
            }
            if (connMgr == null) return null;
            Network eth = null;
            for (Network n : connMgr.getAllNetworks()) {
                NetworkCapabilities nc = connMgr.getNetworkCapabilities(n);
                if (nc == null) continue;
                if (nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) return n;
                if (eth == null && nc.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) eth = n;
            }
            return eth;
        } catch (Exception e) {
            return null;
        }
    }

    private void acquireMulticast() {
        try {
            WifiManager wm = (WifiManager) appCtx.getSystemService(Context.WIFI_SERVICE);
            if (wm != null && mcastLock == null) {
                mcastLock = wm.createMulticastLock("hid-emulator");
                mcastLock.setReferenceCounted(false);
                mcastLock.acquire();
            }
        } catch (Exception ignored) {
        }
    }

    private void releaseMulticast() {
        try {
            if (mcastLock != null && mcastLock.isHeld()) mcastLock.release();
        } catch (Exception ignored) {
        }
        mcastLock = null;
    }

    private static long ipToLong(byte[] b) {
        return ((long) (b[0] & 0xFF) << 24) | ((long) (b[1] & 0xFF) << 16)
                | ((long) (b[2] & 0xFF) << 8) | (long) (b[3] & 0xFF);
    }

    private static String longToIp(long v) {
        return ((v >> 24) & 0xFF) + "." + ((v >> 16) & 0xFF) + "."
                + ((v >> 8) & 0xFF) + "." + (v & 0xFF);
    }

    private void addSweepRange(long base, int prefix, Set<String> localIps) {
        long mask = prefix == 32 ? 0xFFFFFFFFL : ((0xFFFFFFFFL << (32 - prefix)) & 0xFFFFFFFFL);
        long network = base & mask;
        long total = 1L << (32 - prefix);
        if (total > 4096) total = 4096;                 // bounded auto sweep
        for (long i = 1; i < total - 1 && sweepTargets.size() < SWEEP_LIMIT; i++) {
            String ip = longToIp(network + i);
            if (!localIps.contains(ip) && !sweepTargets.contains(ip)) sweepTargets.add(ip);
        }
        String cidr = longToIp(network) + "/" + prefix;
        if (!sweepRanges.contains(cidr)) sweepRanges.add(cidr);
    }

    private static boolean isVirtualIface(String nm) {
        return nm.startsWith("rmnet") || nm.startsWith("ccmni") || nm.startsWith("pdp")
                || nm.startsWith("dummy") || nm.startsWith("tun") || nm.startsWith("p2p")
                || nm.startsWith("clat") || nm.startsWith("sit") || nm.startsWith("ip6tnl")
                || nm.startsWith("v4-") || nm.startsWith("swif");
    }

    private static boolean isLanIface(String nm) {
        return nm.startsWith("wlan") || nm.startsWith("swlan") || nm.startsWith("eth")
                || nm.startsWith("ap");
    }

    private void addIfaceAddresses(NetworkInterface ni, Set<String> localIps, boolean[] found) {
        try {
            if (!ni.isUp() || ni.isLoopback()) return;
        } catch (Exception e) {
            return;
        }
        for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
            InetAddress addr = ia.getAddress();
            int prefix = ia.getNetworkPrefixLength();
            if (!(addr instanceof Inet4Address) || addr.isLoopbackAddress()
                    || addr.isLinkLocalAddress() || prefix <= 0 || prefix > 32) {
                continue;
            }
            found[0] = true;
            String ip = addr.getHostAddress();
            localIps.add(ip);
            if (!lanLocalIps.contains(ip)) lanLocalIps.add(ip);
            InetAddress bc = ia.getBroadcast();
            if (bc != null) {
                String b = bc.getHostAddress();
                if (!broadcastAddrs.contains(b)) broadcastAddrs.add(b);
            }
            long ipInt = ipToLong(addr.getAddress());
            if (prefix < 24) {
                // wide subnet (/16../23): sweep the local /24 around this host
                addSweepRange(ipInt & 0xFFFFFF00L, 24, localIps);
            } else {
                addSweepRange(ipInt, prefix, localIps);
            }
        }
    }

    /**
     * Build broadcast addresses and unicast sweep ranges from real interfaces.
     * WiFi/Ethernet interfaces are preferred so cellular (rmnet/ccmni), TUN and
     * p2p interfaces do not pollute the sweep list; when the phone routes its
     * default traffic over mobile data (WiFi without internet) the socket is
     * bound to the WiFi network in runLoop().
     */
    private void detectBroadcasts() {
        broadcastAddrs.clear();
        broadcastAddrs.add("255.255.255.255");
        broadcastAddrs.add("127.0.0.1");
        sweepTargets.clear();
        sweepRanges.clear();
        lanLocalIps.clear();
        Set<String> localIps = new HashSet<>();
        boolean[] foundIface = new boolean[]{false};
        List<NetworkInterface> preferred = new ArrayList<>();
        List<NetworkInterface> others = new ArrayList<>();
        try {
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                String nm = ni.getName() == null ? "" : ni.getName().toLowerCase();
                if (isVirtualIface(nm)) continue;
                if (isLanIface(nm)) preferred.add(ni);
                else others.add(ni);
            }
        } catch (Exception ignored) {
        }
        for (NetworkInterface ni : preferred) {
            addIfaceAddresses(ni, localIps, foundIface);
        }
        if (!foundIface[0]) {
            for (NetworkInterface ni : others) {
                addIfaceAddresses(ni, localIps, foundIface);
            }
        }
        if (!foundIface[0]) {
            // DHCP info fallback (deprecated but still populated on many ROMs)
            try {
                WifiManager wm = (WifiManager) appCtx.getSystemService(Context.WIFI_SERVICE);
                if (wm != null) {
                    DhcpInfo di = wm.getDhcpInfo();
                    if (di != null && di.ipAddress != 0 && di.netmask != 0) {
                        long ipInt = ((long) (di.ipAddress & 0xFF) << 24)
                                | ((long) ((di.ipAddress >> 8) & 0xFF) << 16)
                                | ((long) ((di.ipAddress >> 16) & 0xFF) << 8)
                                | (long) ((di.ipAddress >> 24) & 0xFF);
                        long maskInt = ((long) (di.netmask & 0xFF) << 24)
                                | ((long) ((di.netmask >> 8) & 0xFF) << 16)
                                | ((long) ((di.netmask >> 16) & 0xFF) << 8)
                                | (long) ((di.netmask >> 24) & 0xFF);
                        int prefix = Long.bitCount(maskInt);
                        long b = (ipInt & maskInt) | (~maskInt & 0xFFFFFFFFL);
                        String bc = longToIp(b);
                        if (!broadcastAddrs.contains(bc)) broadcastAddrs.add(bc);
                        if (prefix >= 24 && prefix <= 32) {
                            addSweepRange(ipInt, prefix, localIps);
                        } else if (prefix > 0) {
                            addSweepRange(ipInt & 0xFFFFFF00L, 24, localIps);
                        }
                    }
                }
            } catch (Exception ignored) {
            }
        }
    }

    /** Unicast PING every swept host, split across 4 worker threads. */
    private void triggerSweep() {
        if (sweepPool == null || sweepFrame == null) return;
        if (!sweeping.compareAndSet(false, true)) return;
        final List<String> targets;
        synchronized (lock) {
            targets = new ArrayList<>(sweepTargets);
        }
        if (targets.isEmpty()) {
            sweeping.set(false);
            return;
        }
        final byte[] frame = sweepFrame;
        final AtomicInteger next = new AtomicInteger(0);
        final AtomicInteger remaining = new AtomicInteger(4);
        for (int w = 0; w < 4; w++) {
            try {
                sweepPool.execute(() -> {
                    try {
                        while (running) {
                            int idx = next.getAndIncrement();
                            if (idx >= targets.size()) break;
                            sendSweep(targets.get(idx), Protocol.PORT, frame);
                            if ((idx & 15) == 15) Thread.sleep(2);
                        }
                    } catch (InterruptedException ignored) {
                    } finally {
                        if (remaining.decrementAndGet() == 0) sweeping.set(false);
                    }
                });
            } catch (Exception e) {
                if (remaining.decrementAndGet() == 0) sweeping.set(false);
            }
        }
    }

    /** Fire-and-forget sweep datagram; never logs per-host errors. */
    private void sendSweep(String ip, int port, byte[] frame) {
        synchronized (sendLock) {
            DatagramSocket s = sock;
            if (s == null || s.isClosed()) return;
            try {
                s.send(new DatagramPacket(frame, frame.length, InetAddress.getByName(ip), port));
            } catch (Exception e) {
                noteSendError(e instanceof IOException ? (IOException) e : new IOException(String.valueOf(e.getMessage())));
            }
        }
    }

    // ------------------------------------------------------------------ helpers
    private int nextSeqLocked() {
        seq = (seq + 1) & 0xFFFF;
        return seq;
    }

    private void log(String level, String text) {
        main.post(() -> listener.onLog(level, text));
    }

    private void notifyDevices() {
        main.post(listener::onDevicesChanged);
    }

    private void notifyState() {
        main.post(listener::onStateChanged);
    }

    public List<Protocol.DeviceInfo> snapshotDevices() {
        synchronized (lock) {
            return new ArrayList<>(devices.values());
        }
    }

    public List<String> snapshotManual() {
        synchronized (lock) {
            return new ArrayList<>(manual);
        }
    }

    public Protocol.DeviceInfo getInfo() {
        return info;
    }

    public boolean isControlled() {
        return controlled;
    }

    public int getTargetUid() {
        return targetUid;
    }

    public String getTargetIp() {
        String ip;
        synchronized (lock) {
            ip = targetIp;
        }
        return ip;
    }

    public int getTargetPort() {
        return targetPort;
    }

    public int getExpectedMode() {
        return expectedMode;
    }

    public long getLeaseRemainingMs() {
        return Math.max(0, leaseDeadline - SystemClock.uptimeMillis());
    }

    public boolean isOnline(int uid) {
        synchronized (lock) {
            Protocol.DeviceInfo d = devices.get(uid);
            return d != null && (SystemClock.uptimeMillis() - d.lastSeen) < ONLINE_MS;
        }
    }

    public boolean isTargetOnline() {
        Protocol.DeviceInfo d = info;
        return d != null && isOnline(d.uid);
    }

    /** Called from any thread: UI threads enqueue, the network thread sends directly. */
    private void sendRaw(String ip, int port, byte[] data) {
        if (ip == null) return;
        if (Thread.currentThread() != netThread) {
            if (!sendQueue.offer(new Outgoing(ip, port, data))) {
                log("WARN", "TX queue full, frame dropped");
            }
            return;
        }
        synchronized (sendLock) {
            DatagramSocket s = sock;
            if (s == null || s.isClosed()) return;
            try {
                s.send(new DatagramPacket(data, data.length, InetAddress.getByName(ip), port));
            } catch (IOException e) {
                log("ERR", "send " + ip + ":" + port + " failed: " + e.getMessage());
                noteSendError(e);
            }
        }
    }

    private void noteSendError(IOException e) {
        long now = SystemClock.uptimeMillis();
        if (sendErrCount == 0) sendErrFirstAt = now;
        sendErrCount++;
        String m = e.getMessage() == null ? "" : e.getMessage().toLowerCase();
        if (!sendErrHintShown && (m.contains("unreach") || m.contains("no route") || m.contains("network is unreachable"))) {
            sendErrHintShown = true;
            log("ERR", "Network unreachable: 1) confirm the phone WiFi is on the same SSID/subnet as the device,"
                    + " 2) check the system per-app network permission (WLAN) for this app,"
                    + " 3) disable WLAN-assistant that forces cellular. Retrying with socket rebind...");
        }
    }

    /** Recreate the UDP socket (rebinding to the LAN network) after persistent send failures. */
    private void rebuildSocket() {
        synchronized (sendLock) {
            DatagramSocket old = sock;
            DatagramSocket ns;
            try {
                ns = new DatagramSocket();
                ns.setBroadcast(true);
                ns.setSoTimeout(12);
            } catch (Exception e) {
                log("ERR", "socket rebind failed: " + e.getMessage());
                return;
            }
            if (wifiNet != null) {
                try {
                    wifiNet.bindSocket(ns);
                    log("INFO", "Socket rebound to LAN network");
                } catch (Exception e) {
                    log("WARN", "Socket rebind to LAN network failed: " + e.getMessage());
                }
            } else {
                log("INFO", "Socket rebound (default network)");
            }
            sock = ns;
            if (old != null) {
                try {
                    old.close();
                } catch (Exception ignored) {
                }
            }
        }
    }

    private void drainSendQueue() {
        Outgoing o;
        while ((o = sendQueue.poll()) != null) {
            sendRaw(o.ip, o.port, o.data);
        }
    }

    private void sendCommand(String label, byte[] frame, boolean logTx) {
        String ip;
        int port;
        synchronized (lock) {
            ip = targetIp;
            port = targetPort;
        }
        if (ip == null) {
            log("WARN", "No target selected");
            return;
        }
        sendRaw(ip, port, frame);
        if (logTx) log("TX", label);
    }

    // ------------------------------------------------------------------ manual targets / selection
    public static String normalizeTarget(String text) {
        if (text == null) return null;
        String s = text.trim();
        if (s.isEmpty()) return null;
        String host = s;
        int port = Protocol.PORT;
        int idx = s.lastIndexOf(':');
        if (idx > 0) {
            host = s.substring(0, idx);
            try {
                port = Integer.parseInt(s.substring(idx + 1));
            } catch (NumberFormatException e) {
                return null;
            }
            if (port < 1 || port > 65535) return null;
        }
        String[] parts = host.split("\\.");
        if (parts.length != 4) return null;
        for (String p : parts) {
            try {
                int v = Integer.parseInt(p);
                if (v < 0 || v > 255) return null;
            } catch (NumberFormatException e) {
                return null;
            }
        }
        return host + ":" + port;
    }

    public void setManual(List<String> entries) {
        synchronized (lock) {
            manual.clear();
            manual.addAll(entries);
        }
        forcePing = true;
    }

    public void addManual(String hostPort) {
        synchronized (lock) {
            if (!manual.contains(hostPort)) manual.add(hostPort);
        }
        forcePing = true;
    }

    public void removeManual(String hostPort) {
        synchronized (lock) {
            manual.remove(hostPort);
        }
        notifyDevices();
    }

    public void scanNow() {
        forcePing = true;
        sweepRequested = true;
    }

    public void forgetDevice(int uid) {
        synchronized (lock) {
            devices.remove(uid);
            onlineSet.remove(uid);
        }
        notifyDevices();
    }

    public void selectTargetUid(int uid) {
        synchronized (lock) {
            if (controlled && targetIp != null) {
                sendRaw(targetIp, targetPort, Protocol.pack(Protocol.T_RELEASE, nextSeqLocked(), null));
            }
            resetOwnershipLocked();
            targetUid = uid;
            Protocol.DeviceInfo d = devices.get(uid);
            targetIp = d != null ? d.ip : null;
            targetPort = d != null ? d.port : Protocol.PORT;
            info = d;
            log("INFO", "Target -> " + Protocol.formatUid(uid) + (targetIp != null ? "  " + targetIp + ":" + targetPort : ""));
        }
        forcePing = true;
        notifyState();
    }

    public void selectManual(String hostPort) {
        int idx = hostPort.lastIndexOf(':');
        String ip = hostPort.substring(0, idx);
        int port = Integer.parseInt(hostPort.substring(idx + 1));
        synchronized (lock) {
            if (controlled && targetIp != null) {
                sendRaw(targetIp, targetPort, Protocol.pack(Protocol.T_RELEASE, nextSeqLocked(), null));
            }
            resetOwnershipLocked();
            targetUid = -1;
            targetIp = ip;
            targetPort = port;
            info = null;
            for (Protocol.DeviceInfo d : devices.values()) {
                if (d.ip.equals(ip) && d.port == port) {
                    targetUid = d.uid;
                    info = d;
                    break;
                }
            }
            log("INFO", "Target -> " + ip + ":" + port);
        }
        forcePing = true;
        notifyState();
    }

    private void resetOwnershipLocked() {
        controlled = false;
        reclaiming = false;
        expectedMode = -1;
        leaseDeadline = 0;
        pendDirty = false;
        pendDx = pendDy = pendWheel = 0;
        pendBtn = 0;
        sentBtn = 0;
    }

    // ------------------------------------------------------------------ commands
    public void claim(boolean force) {
        synchronized (lock) {
            if (targetIp == null) {
                log("WARN", "No target selected");
                return;
            }
            ByteBuffer bb = ByteBuffer.allocate(5).order(ByteOrder.LITTLE_ENDIAN);
            bb.putInt(nonce);
            bb.put((byte) (force ? 1 : 0));
            byte[] frame = Protocol.pack(Protocol.T_CLAIM, nextSeqLocked(), bb.array());
            sendRaw(targetIp, targetPort, frame);
        }
        log("TX", force ? "CLAIM (force)" : "CLAIM");
    }

    public void release() {
        synchronized (lock) {
            reclaiming = false;
            if (targetIp == null) return;
            sendRaw(targetIp, targetPort, Protocol.pack(Protocol.T_RELEASE, nextSeqLocked(), null));
        }
        log("TX", "RELEASE");
    }

    public void releaseAll() {
        synchronized (lock) {
            if (targetIp == null) return;
            sendRaw(targetIp, targetPort, Protocol.pack(Protocol.T_RELEASE_ALL, nextSeqLocked(), null));
        }
        log("TX", "RELEASE_ALL");
    }

    public void setMode(int mode) {
        synchronized (lock) {
            if (targetIp == null) return;
            expectedMode = mode;
            sendRaw(targetIp, targetPort, Protocol.pack(Protocol.T_SET_MODE, nextSeqLocked(), new byte[]{(byte) mode}));
        }
        log("TX", "SET_MODE " + Protocol.modeName(mode));
        notifyState();
    }

    public void reboot() {
        synchronized (lock) {
            if (targetIp == null) return;
            sendRaw(targetIp, targetPort, Protocol.pack(Protocol.T_REBOOT, nextSeqLocked(), null));
        }
        log("TX", "REBOOT");
    }

    public void factoryReset() {
        synchronized (lock) {
            if (targetIp == null) return;
            sendRaw(targetIp, targetPort, Protocol.pack(Protocol.T_FACTORY, nextSeqLocked(), null));
        }
        log("TX", "FACTORY_RESET");
    }

    public void setConfig(String ssid, String password, boolean reboot) {
        byte[] sb = ssid.getBytes(StandardCharsets.UTF_8);
        byte[] pb = password.getBytes(StandardCharsets.UTF_8);
        int sl = Math.min(32, sb.length);
        int pl = Math.min(64, pb.length);
        ByteBuffer bb = ByteBuffer.allocate(1 + sl + 1 + pl + 1);
        bb.put((byte) sl);
        bb.put(sb, 0, sl);
        bb.put((byte) pl);
        bb.put(pb, 0, pl);
        bb.put((byte) (reboot ? 1 : 0));
        synchronized (lock) {
            if (targetIp == null) return;
            sendRaw(targetIp, targetPort, Protocol.pack(Protocol.T_SET_CONFIG, nextSeqLocked(), bb.array()));
        }
        log("TX", "SET_CONFIG ssid=" + ssid + " reboot=" + (reboot ? 1 : 0));
    }

    // ------------------------------------------------------------------ HID senders
    public void sendKb(byte[] report) {
        if (report == null || report.length != 8) return;
        synchronized (lock) {
            if (!controlled || targetIp == null) return;
            byte[] frame = Protocol.pack(Protocol.T_KB_REPORT, nextSeqLocked(), report);
            kbTx++;
            sendRaw(targetIp, targetPort, frame);
        }
    }

    public void mouseMove(int dx, int dy) {
        synchronized (lock) {
            if (!controlled) return;
            pendDx += dx;
            pendDy += dy;
            pendDirty = true;
        }
    }

    public void mouseButtons(int mask) {
        synchronized (lock) {
            if (!controlled) return;
            pendBtn = mask & 0x07;
            pendDirty = true;
        }
    }

    public void mouseWheel(int wheel) {
        synchronized (lock) {
            if (!controlled) return;
            pendWheel += wheel;
            pendDirty = true;
        }
    }

    private static int clamp127(int v) {
        if (v > 127) return 127;
        if (v < -127) return -127;
        return v;
    }

    private void flushMouse() {
        String ip = null;
        int port = 0;
        byte[] frame = null;
        synchronized (lock) {
            if (!controlled || targetIp == null) {
                pendDx = pendDy = pendWheel = 0;
                pendDirty = false;
                return;
            }
            if (!pendDirty) return;
            int dx = clamp127(pendDx);
            int dy = clamp127(pendDy);
            int wh = clamp127(pendWheel);
            int btn = pendBtn;
            if (dx == 0 && dy == 0 && wh == 0 && btn == sentBtn) {
                pendDirty = false;
                return;
            }
            pendDx -= dx;
            pendDy -= dy;
            pendWheel -= wh;
            sentBtn = btn;
            pendDirty = (pendDx != 0 || pendDy != 0 || pendWheel != 0);
            byte[] payload = new byte[]{(byte) btn, (byte) dx, (byte) dy, (byte) wh};
            frame = Protocol.pack(Protocol.T_MS_REL, nextSeqLocked(), payload);
            ip = targetIp;
            port = targetPort;
            msTx++;
        }
        if (frame != null) sendRaw(ip, port, frame);
    }

    // ------------------------------------------------------------------ discovery
    private void sendPing(String ip, int port, long now) {
        synchronized (lock) {
            int s = nextSeqLocked();
            pendingPings.put(s, now);
            if (pendingPings.size() > 128) pendingPings.clear();
            byte[] payload = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putInt(pingNonce).array();
            sendRaw(ip, port, Protocol.pack(Protocol.T_PING, s, payload));
        }
    }

    private void discover(long now) {
        LinkedHashSet<String> dests = new LinkedHashSet<>();
        synchronized (lock) {
            for (String a : broadcastAddrs) dests.add(a + ":" + Protocol.PORT);
            dests.addAll(manual);
            for (Protocol.DeviceInfo d : devices.values()) {
                dests.add(d.ip + ":" + (d.port == 0 ? Protocol.PORT : d.port));
            }
            if (targetIp != null) dests.add(targetIp + ":" + targetPort);
        }
        for (String hp : dests) {
            int idx = hp.lastIndexOf(':');
            if (idx <= 0) continue;
            try {
                sendPing(hp.substring(0, idx), Integer.parseInt(hp.substring(idx + 1)), now);
            } catch (NumberFormatException ignored) {
            }
        }
    }

    private void sendHeartbeat() {
        synchronized (lock) {
            if (targetIp == null) return;
            byte[] payload = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putInt(nonce).array();
            sendRaw(targetIp, targetPort, Protocol.pack(Protocol.T_HEARTBEAT, nextSeqLocked(), payload));
        }
    }

    private void sendInfoRequest(long now) {
        synchronized (lock) {
            if (targetIp == null) return;
            int s = nextSeqLocked();
            pendingInfo.put(s, now);
            if (pendingInfo.size() > 32) pendingInfo.clear();
            sendRaw(targetIp, targetPort, Protocol.pack(Protocol.T_INFO, s, null));
        }
    }

    // ------------------------------------------------------------------ receive
    private void onPacket(byte[] data, int len, String fromIp, int fromPort) {
        long now = SystemClock.uptimeMillis();
        rxPackets++;
        Protocol.Frame f = Protocol.unpack(data, len);
        if (f == null) {
            log("WARN", "RX invalid frame from " + fromIp);
            return;
        }
        if (f.type != Protocol.T_ACK || f.payload == null || f.payload.length < 4) return;
        int acked = f.payload[0] & 0xFF;
        int code = f.payload[1] & 0xFF;
        int pseq = (f.payload[2] & 0xFF) | ((f.payload[3] & 0xFF) << 8);
        byte[] body = Arrays.copyOfRange(f.payload, 4, f.payload.length);
        String name = Protocol.typeName(acked);

        if (code != Protocol.C_OK) {
            log("WARN", "ACK " + name + " seq=" + pseq + " -> " + Protocol.codeName(code));
            if (acked == Protocol.T_HEARTBEAT && controlled) {
                // Lease expired / device lost us (packet loss, WiFi hiccup, reboot).
                // Keep capture alive and re-claim immediately instead of dropping.
                if (!reclaiming) {
                    reclaiming = true;
                    reclaimDeadline = now + RECLAIM_GRACE_MS;
                    reclaimNext = 0;
                    log("WARN", "Lease lost (" + Protocol.codeName(code) + "), re-claiming...");
                } else {
                    reclaimNext = 0;
                }
                notifyState();
                return;
            }
            if (acked == Protocol.T_CLAIM && reclaiming) {
                reclaiming = false;
                synchronized (lock) {
                    controlled = false;
                    pendDirty = false;
                    sentBtn = 0;
                }
                log("WARN", "Re-claim rejected: " + Protocol.codeName(code));
                main.post(() -> listener.onControlLost(Protocol.codeName(code)));
                notifyState();
                return;
            }
            boolean lost = false;
            if (acked == Protocol.T_CLAIM && controlled) {
                controlled = false;
                lost = true;
            }
            if (lost) {
                main.post(() -> listener.onControlLost(Protocol.codeName(code)));
            }
            notifyState();
            return;
        }

        if (acked == Protocol.T_PING || acked == Protocol.T_INFO) {
            Protocol.DeviceInfo d = Protocol.DeviceInfo.parse(body, 0, body.length);
            if (d == null) {
                log("WARN", "Bad DeviceInfo length " + body.length);
                return;
            }
            Float rtt = null;
            synchronized (lock) {
                Long t0 = (acked == Protocol.T_PING) ? pendingPings.remove(pseq) : pendingInfo.remove(pseq);
                if (t0 != null) rtt = (float) (now - t0);
            }
            d.ip = fromIp;
            if (d.port == 0) d.port = Protocol.PORT;
            upsertDevice(d, rtt, now);
            return;
        }

        if (acked == Protocol.T_CLAIM) {
            boolean was = controlled;
            boolean wasReclaim = reclaiming;
            reclaiming = false;
            synchronized (lock) {
                controlled = true;
                leaseDeadline = now + LEASE_MS;
                sentBtn = 0;
                pendDirty = false;
            }
            if (was || wasReclaim) {
                log("INFO", "Control re-acquired (seq=" + pseq + ")");
            } else {
                log("INFO", "Control acquired (seq=" + pseq + ")");
                main.post(listener::onControlGained);
            }
            notifyState();
            return;
        }
        if (acked == Protocol.T_HEARTBEAT) {
            leaseDeadline = now + LEASE_MS;
            return;
        }
        if (acked == Protocol.T_RELEASE) {
            reclaiming = false;
            controlled = false;
            leaseDeadline = 0;
            log("INFO", "Control released");
            notifyState();
            return;
        }
        if (acked == Protocol.T_SET_MODE) {
            int mode = body.length > 0 ? (body[0] & 0xFF) : expectedMode;
            expectedMode = -1;
            log("INFO", "Mode confirmed: " + Protocol.modeName(mode));
            notifyState();
            return;
        }
        if (acked == Protocol.T_RELEASE_ALL) {
            synchronized (lock) {
                sentBtn = 0;
            }
            log("INFO", "All keys released");
            return;
        }
        if (acked == Protocol.T_REBOOT || acked == Protocol.T_FACTORY || acked == Protocol.T_SET_CONFIG) {
            log("INFO", "ACK " + name);
            if (acked == Protocol.T_REBOOT || acked == Protocol.T_FACTORY) {
                reclaiming = false;
                controlled = false;
                notifyState();
            }
        }
    }

    private void upsertDevice(Protocol.DeviceInfo d, Float rtt, long now) {
        boolean changed = false;
        boolean newDev = false;
        boolean targetHit = false;
        synchronized (lock) {
            Protocol.DeviceInfo old = devices.get(d.uid);
            if (old != null && old.uid == targetUid && d.ip.startsWith("127.") && !old.ip.startsWith("127.")) {
                d.ip = old.ip;
            }
            newDev = old == null;
            if (newDev || old.ip.equals(d.ip) == false || old.mode != d.mode || old.ctrl != d.ctrl
                    || old.port != d.port || !onlineSet.contains(d.uid)) {
                changed = true;
            }
            if (rtt == null && old != null) d.rttMs = old.rttMs;
            if (rtt != null) d.rttMs = rtt;
            d.lastSeen = now;
            devices.put(d.uid, d);
            onlineSet.add(d.uid);
            if (newDev) {
                log("INFO", "Device " + Protocol.formatUid(d.uid) + " at " + d.ip + ":" + d.port
                        + "  fw " + d.fwMajor + "." + d.fwMinor + "  mode " + Protocol.modeName(d.mode));
            }
            if (targetUid != -1 && targetUid == d.uid) {
                targetHit = true;
            } else if (targetIp != null && targetIp.equals(d.ip) && targetPort == d.port) {
                targetUid = d.uid;
                targetHit = true;
            } else if (targetUid != -1 && targetIp == null) {
                targetHit = true;
            }
            if (targetHit) {
                targetIp = d.ip;
                targetPort = d.port;
                info = d;
            }
        }
        if (changed) notifyDevices();
        if (targetHit) notifyState();
    }

    private void checkLease(long now) {
        if (controlled && !reclaiming && now > leaseDeadline) {
            controlled = false;
            synchronized (lock) {
                pendDirty = false;
            }
            log("WARN", "Lease expired, control released");
            main.post(() -> listener.onControlLost("lease expired"));
            notifyState();
        }
    }

    private void checkOnline(long now) {
        boolean changed = false;
        synchronized (lock) {
            Set<Integer> nowOnline = new HashSet<>();
            for (Protocol.DeviceInfo d : devices.values()) {
                if (now - d.lastSeen < ONLINE_MS) nowOnline.add(d.uid);
            }
            if (!nowOnline.equals(onlineSet)) {
                onlineSet.clear();
                onlineSet.addAll(nowOnline);
                changed = true;
            }
        }
        if (changed) {
            notifyDevices();
            notifyState();
        }
    }

    // ------------------------------------------------------------------ loop
    private void runLoop() {
        netThread = Thread.currentThread();
        try {
            sock = new DatagramSocket();
            sock.setBroadcast(true);
            sock.setSoTimeout(12);
        } catch (SocketException e) {
            log("ERR", "socket setup failed: " + e.getMessage());
            running = false;
            return;
        }
        // Phones often keep mobile data as the default network when WiFi has no
        // internet (campus / lab AP). Bind socket + process to WiFi so LAN unicast
        // and broadcast leave through wlan0 instead of the cellular interface.
        wifiNet = pickLanNetwork();
        if (wifiNet != null) {
            try {
                wifiNet.bindSocket(sock);
                log("INFO", "Socket bound to LAN network");
            } catch (Exception e) {
                log("WARN", "Socket bind to LAN network failed: " + e.getMessage());
            }
            try {
                if (connMgr != null) connMgr.bindProcessToNetwork(wifiNet);
            } catch (Exception ignored) {
            }
        } else {
            log("WARN", "No WiFi/Ethernet network found, using default network");
        }
        acquireMulticast();
        detectBroadcasts();
        String localTxt = "";
        try {
            localTxt = sock.getLocalAddress() != null ? sock.getLocalAddress().getHostAddress() : "";
        } catch (Exception ignored) {
        }
        log("INFO", "UDP port " + sock.getLocalPort() + (localTxt.isEmpty() ? "" : " local " + localTxt)
                + ", device port " + Protocol.PORT);
        log("INFO", "LAN IP " + (lanLocalIps.isEmpty() ? "-" : lanLocalIps.get(0))
                + (wifiNet != null ? " (bound to LAN network)" : " (default network)"));
        if (!sweepRanges.isEmpty()) {
            log("INFO", "Sweep " + sweepRanges + " (" + sweepTargets.size() + " hosts, 4 threads)");
        }
        long nextDisc = 0, nextHb = 0, nextInfo = 0, nextOnline = 0, nextSweep = 0;
        byte[] buf = new byte[512];
        while (running) {
            try {
                DatagramPacket p = new DatagramPacket(buf, buf.length);
                sock.receive(p);
                onPacket(buf, p.getLength(), p.getAddress().getHostAddress(), p.getPort());
            } catch (SocketTimeoutException ignored) {
            } catch (IOException e) {
                if (running) {
                    log("ERR", "socket: " + e.getMessage());
                    try {
                        Thread.sleep(50);
                    } catch (InterruptedException ignored) {
                    }
                }
            }
            drainSendQueue();
            long now = SystemClock.uptimeMillis();
            if (sendErrCount >= 12 && now - sendErrFirstAt > 3000) {
                sendErrCount = 0;
                rebuildSocket();
            }
            flushMouse();
            if (forcePing || now >= nextDisc) {
                if (forcePing) sweepRequested = true;
                forcePing = false;
                nextDisc = now + 2000;
                discover(now);
                nextInfo = 0;
            }
            if (sweepRequested || now >= nextSweep) {
                sweepRequested = false;
                nextSweep = now + 5000;
                triggerSweep();
            }
            // seamless re-claim after lease loss
            if (reclaiming && targetIp != null) {
                if (now > reclaimDeadline) {
                    reclaiming = false;
                    synchronized (lock) {
                        controlled = false;
                        pendDirty = false;
                        sentBtn = 0;
                    }
                    log("WARN", "Re-claim timed out, control released");
                    main.post(() -> listener.onControlLost("lease expired"));
                    notifyState();
                } else if (now >= reclaimNext) {
                    reclaimNext = now + RECLAIM_RETRY_MS;
                    claim(false);
                }
            }
            if (controlled && !reclaiming && targetIp != null && now >= nextHb) {
                nextHb = now + 500;
                sendHeartbeat();
            }
            if (targetIp != null && now >= nextInfo) {
                nextInfo = now + 1000;
                sendInfoRequest(now);
            }
            if (now >= nextOnline) {
                nextOnline = now + 500;
                checkOnline(now);
            }
            checkLease(now);
        }
        try {
            if (sock != null) sock.close();
        } catch (Exception ignored) {
        }
        sock = null;
        releaseMulticast();
    }
}
