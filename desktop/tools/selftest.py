"""End-to-end self test of the desktop client against tools/sim_device.py.

Run:  QT_QPA_PLATFORM=offscreen python tools/selftest.py
Saves screenshots to docs/screenshots/.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DESKTOP = os.path.dirname(HERE)
ROOT = os.path.dirname(DESKTOP)
SHOTS = os.path.join(ROOT, "docs", "screenshots")
os.makedirs(SHOTS, exist_ok=True)
sys.path.insert(0, DESKTOP)

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from hidemu import theme  # noqa: E402
from hidemu.window import MainWindow  # noqa: E402


def pump(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(theme.QSS)
    win = MainWindow()
    win.show()

    sim_out = open(os.path.join(SHOTS, "sim_output.log"), "w", encoding="utf-8")
    sim = subprocess.Popen(
        [sys.executable, os.path.join(HERE, "sim_device.py"), "--frames", "--mode", "0",
         "--bind", "127.0.0.1"],
        stdout=sim_out, stderr=subprocess.STDOUT, cwd=DESKTOP)

    failures = []
    try:
        # isolate the sweep to the simulator; never claim other devices on the LAN
        win.net.set_scan_scope("127.0.0.1")
        # wait for discovery of the local simulator
        t0 = time.monotonic()
        while time.monotonic() - t0 < 8 and not any(d.ip == "127.0.0.1" for d in win.net.devices.values()):
            pump(app, 0.1)
        sim_uid = next((u for u, d in win.net.devices.items() if d.ip == "127.0.0.1"), None)
        if sim_uid is None:
            failures.append("device not discovered")
            return finish(app, win, sim, failures)

        uid = sim_uid
        win.net.select_target(uid=uid)
        pump(app, 0.4)
        print("discovered uid=%08X target=%s:%d" % (uid, win.net.target_ip, win.net.target_port))

        # claim
        win.net.claim()
        pump(app, 0.4)
        print("controlled:", win.net.controlled)
        if not win.net.controlled:
            failures.append("claim failed")

        # mode switch
        win.net.set_mode(2)
        pump(app, 0.5)
        info = win.net.info
        print("mode after SET_MODE:", info.mode if info else None)
        if not info or info.mode != 2:
            failures.append("mode switch failed")

        # keyboard 'a' press/release through the same path hooks use
        win._cb_kb(bytes([0, 0, 0x04, 0, 0, 0, 0, 0]))
        win._cb_kb(bytes(8))
        # strict-check negative cases: duplicate seq is impossible from client; send bad report directly
        win._cb_move(5, -3)
        win._cb_buttons(0x01)
        win._cb_buttons(0x00)
        win._cb_wheel(1)
        pump(app, 0.3)

        # typing pad
        win.typeEdit.setText("Hi!")
        win._on_send_text()
        pump(app, 1.0)

        # simulated capture log lines for the input view
        win._cb_hook_log("IN", "KB A")
        win._cb_hook_log("IN", "KB release")
        win.tabDebug.setChecked(True)
        win._on_tab_changed(1)
        pump(app, 0.2)
        win.grab().save(os.path.join(SHOTS, "desktop_debug.png"))
        win.tabInput.setChecked(True)
        win._on_tab_changed(0)
        pump(app, 0.2)
        win.grab().save(os.path.join(SHOTS, "desktop_main.png"))

        # switch language to EN for a screenshot
        win._toggle_lang()
        pump(app, 0.3)
        win.grab().save(os.path.join(SHOTS, "desktop_main_en.png"))
        win._toggle_lang()
        pump(app, 0.2)

        info = win.net.info
        print("stats:", win.net.kb_tx, win.net.ms_tx, win.net.rx_packets,
              "dev:", vars(info) if info else None)

        # ---------------- serial configuration page (loopback device) ----------------
        from sim_serial_device import LoopbackSerial  # noqa: E402
        win._enter_config_page()
        pump(app, 0.3)
        win.grab().save(os.path.join(SHOTS, "desktop_config_idle.png"))
        # device configured at 115200 -> client must auto-detect the baud rate
        dev = LoopbackSerial(state={"baud": 115200}, baudrate=9600)
        win.cfg.attach(dev)
        win._cfg_set_msg("", False)
        win.cfg.identify_async()
        t0 = time.monotonic()
        while time.monotonic() - t0 < 6 and not (win._cfg_locked and win.cfgSsidEdit.text()):
            pump(app, 0.05)
        if not win._cfg_locked:
            failures.append("serial identify failed")
        else:
            print("identified:", win._cfg_info, "fields:", win.cfgUidEdit.text(),
                  win.cfgHostEdit.text(), win.cfgSsidEdit.text(), win.cfgPassEdit.text())
            if win.cfgSsidEdit.text() != "lab-wifi" or win.cfgPassEdit.text() != "secret123":
                failures.append("serial config read mismatch")
            if win.cfgUidEdit.text() != "48494401":
                failures.append("serial uid mismatch")
            if not win._cfg_net_supported or win.cfgNetCombo.currentIndex() != 0:
                failures.append("net mode not detected as DHCP")
            # --- static IP: invalid gateway outside subnet must be rejected locally ---
            win.cfgNetCombo.setCurrentIndex(1)
            win.cfgIpEdit.setText("10.22.183.50")
            win.cfgMaskEdit.setText("255.255.255.0")
            win.cfgGwEdit.setText("10.22.184.1")
            win.cfgDnsEdit.setText("8.8.8.8")
            pump(app, 0.1)
            win._cfg_on_save(False)
            pump(app, 0.2)
            if not win._cfg_msg_error or dev.state.get("ip_mode") != "dhcp":
                failures.append("invalid static network was not rejected")

            # --- valid static IP + other edits, save without reboot ---
            new_pass = 'p@ss "quoted" \ 1'
            win.cfgHostEdit.setText("Lab-Desk")          # firmware lowercases -> lab-desk
            win.cfgSsidEdit.setText("office 5g")
            win.cfgPassEdit.setText(new_pass)
            win._cfg_random_uid()
            new_uid = win.cfgUidEdit.text()
            win.cfgGwEdit.setText("10.22.183.1")
            print("new uid:", new_uid)
            pump(app, 0.2)
            win._cfg_on_save(False)
            t0 = time.monotonic()
            while time.monotonic() - t0 < 4 and (win._cfg_busy or dev.state.get("ip_mode") != "static"):
                pump(app, 0.05)
            print("after static save:", {k: dev.state.get(k) for k in
                                        ("ip_mode", "ip", "mask", "gw", "dns", "stored_host", "stored_uid")})
            if dev.state.get("ip_mode") != "static" or dev.state.get("ip") != "10.22.183.50"                     or dev.state.get("mask") != "255.255.255.0" or dev.state.get("gw") != "10.22.183.1"                     or dev.state.get("dns") != "8.8.8.8":
                failures.append("serial save static net mismatch")
            if dev.state.get("ssid") != "office 5g" or dev.state.get("pass") != new_pass:
                failures.append("serial save ssid/pass mismatch")
            if dev.state.get("stored_host") != "lab-desk" or dev.state.get("host") != "lab-desk":
                failures.append("serial save host mismatch")
            if dev.state.get("stored_uid") != int(new_uid, 16):
                failures.append("serial save uid mismatch")
            if win.cfgIpEdit.text() != "10.22.183.50" or win.cfgNetCombo.currentIndex() != 1:
                failures.append("static fields not refreshed from reply")
            win.grab().save(os.path.join(SHOTS, "desktop_config.png"))

            # --- switch back to DHCP; stored static values stay in EEPROM ---
            win.cfgNetCombo.setCurrentIndex(0)
            pump(app, 0.1)
            win._cfg_on_save(False)
            t0 = time.monotonic()
            while time.monotonic() - t0 < 4 and (win._cfg_busy or dev.state.get("ip_mode") != "dhcp"):
                pump(app, 0.05)
            if dev.state.get("ip_mode") != "dhcp" or dev.state.get("ip") != "10.22.183.50":
                failures.append("switch to DHCP failed or static values lost")
            if win.cfgNetCombo.currentIndex() != 0 or win.cfgIpEdit.text() != "10.22.183.50":
                failures.append("DHCP reply did not keep static fields for quick re-enable")

            # --- back to static and save + reboot ---
            win.cfgNetCombo.setCurrentIndex(1)
            pump(app, 0.1)
            win._cfg_on_save(True)
            t0 = time.monotonic()
            while time.monotonic() - t0 < 5 and (win._cfg_locked or dev.reboots == 0):
                pump(app, 0.05)
            print("after reboot save:", dev.state.get("ip_mode"), dev.state.get("ip"), "reboots:", dev.reboots)
            if dev.state.get("ip_mode") != "static" or dev.state.get("ip") != "10.22.183.50":
                failures.append("static re-enable failed")
            if dev.reboots != 1:
                failures.append("serial reboot not requested")

        # ---------------- LAN sweep scope parsing ----------------
        from hidemu import lanscan  # noqa: E402
        fake = [lanscan.Iface("wlan0", "10.22.183.102", 24, "10.22.183.255")]
        auto = lanscan.parse_scope("auto", fake)
        if len(auto) != 253 or "10.22.183.104" not in auto or "10.22.183.102" in auto:
            failures.append("auto sweep range wrong: %d" % len(auto))
        wide = lanscan.parse_scope("auto", [lanscan.Iface("wlan0", "10.22.183.102", 16, "10.22.255.255")])
        if "10.22.183.104" not in wide or len(wide) != 253:
            failures.append("wide-subnet auto sweep should cover local /24")
        rng = lanscan.parse_scope("10.22.183.1-10.22.183.254", fake)
        if len(rng) != 253 or "10.22.183.254" not in rng or "10.22.183.102" in rng:
            failures.append("range scope parse wrong")
        try:
            lanscan.parse_scope("10.0.0.0/8", fake)
            failures.append("oversized scope not rejected")
        except ValueError:
            pass
        win._leave_config_page()
        pump(app, 0.2)

        # release
        win.net.release()
        pump(app, 0.4)
        print("controlled after release:", win.net.controlled)
        if win.net.controlled:
            failures.append("release failed")
    finally:
        pass
    return finish(app, win, sim, failures)


def finish(app, win, sim, failures):
    try:
        win.close()
    except Exception:
        pass
    pump(app, 0.3)
    sim.terminate()
    try:
        sim.wait(2)
    except Exception:
        sim.kill()
    if failures:
        print("FAILURES:", failures)
        return 1
    print("SELFTEST OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
