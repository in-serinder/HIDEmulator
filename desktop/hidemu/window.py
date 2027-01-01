"""Main window of the desktop control console."""
from __future__ import annotations

import random
import time
from collections import deque
from datetime import datetime
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt, QSize, QTimer, Signal, QLocale, QSettings
from PySide6.QtGui import QAction, QClipboard, QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QStackedWidget, QVBoxLayout, QWidget,
)

from . import hidmap, protocol as P, theme
from .hooks import InputCapture
from .i18n import Translator
from .net import NetClient
from .serialcfg import SerialConfigClient, normalize_uid_text, validate_host, validate_net
from .widgets import DeviceRow, LogView, ModeButton, Pill, StatusDot, ToggleSwitch

LOG_COLORS = {
    "TX": "#74A7FF",
    "INFO": "#9AA8BD",
    "WARN": theme.WARN,
    "ERR": theme.ERR,
    "OK": theme.OK,
}


def _ts() -> str:
    now = datetime.now()
    return now.strftime("%H:%M:%S.") + "%03d" % (now.microsecond // 1000)


class DeviceNetDialog(QDialog):
    def __init__(self, parent, tr):
        super().__init__(parent)
        self.setWindowTitle(tr.tr("net_cfg_title"))
        self.setModal(True)
        self.setMinimumWidth(380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(8)

        cap1 = QLabel(tr.tr("ssid"))
        cap1.setObjectName("caption")
        self.ssid = QLineEdit()
        self.ssid.setMaxLength(32)
        cap2 = QLabel(tr.tr("password"))
        cap2.setObjectName("caption")
        self.pw = QLineEdit()
        self.pw.setMaxLength(64)
        self.pw.setEchoMode(QLineEdit.Password)
        lay.addWidget(cap1)
        lay.addWidget(self.ssid)
        lay.addSpacing(6)
        lay.addWidget(cap2)
        lay.addWidget(self.pw)
        lay.addSpacing(12)

        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton(tr.tr("cancel"))
        ok = QPushButton(tr.tr("apply_reboot"))
        ok.setObjectName("primary")
        cancel.clicked.connect(self.reject)
        ok.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

    def values(self) -> Tuple[str, str]:
        return self.ssid.text().strip(), self.pw.text()


class MainWindow(QMainWindow):
    hookLog = Signal(str, str)
    panicSignal = Signal()

    def __init__(self):
        super().__init__()
        self.settings = QSettings("HIDEmulator", "HIDEmulatorDesktop")
        lang = self.settings.value("lang", "", str)
        if lang not in ("en", "zh"):
            lang = "zh" if QLocale.system().name().lower().startswith("zh") else "en"
        self.tr_ = Translator(lang)

        self.manual: List[Tuple[str, int]] = []
        for entry in self.settings.value("manual", [], list) or []:
            parsed = self._parse_target(str(entry))
            if parsed and parsed not in self.manual:
                self.manual.append(parsed)

        self._capturing = False
        self._list_updating = False
        self._type_queue: deque = deque()
        self._blink_on = False
        self._last_rows_sig = None
        self._pending_last_uid: Optional[int] = None
        last = str(self.settings.value("last_uid", "", str) or "").strip()
        if last:
            try:
                self._pending_last_uid = int(last, 16)
            except ValueError:
                self._pending_last_uid = None

        self.net = NetClient(self)
        self.net.set_manual(self.manual)

        self.cfg = SerialConfigClient(self)
        self.configPage = None
        self._cfg_locked = False
        self._cfg_busy = False
        self._cfg_autoread = False
        self._cfg_info = {}
        self._cfg_msg = ""
        self._cfg_msg_error = False
        self._cfg_net_supported = False

        self.capture: Optional[InputCapture] = None
        try:
            self.capture = InputCapture(
                on_kb=self._cb_kb, on_move=self._cb_move, on_buttons=self._cb_buttons,
                on_wheel=self._cb_wheel, on_panic=self._cb_panic, on_log=self._cb_hook_log)
            self.capture.sensitivity = int(self.settings.value("sens", 100, int)) / 100.0
            self.capture.invert_scroll = self.settings.value("invert", False, bool)
        except Exception as exc:  # pynput missing / unsupported display server
            self.capture = None
            self._capture_error = str(exc)

        self._build_ui()
        self._connect()
        self._retranslate()
        self._restore_state()
        self.net.start()

        self.ui_timer = QTimer(self)
        self.ui_timer.setInterval(100)
        self.ui_timer.timeout.connect(self._tick)
        self.ui_timer.start()

        self.type_timer = QTimer(self)
        self.type_timer.setInterval(25)
        self.type_timer.timeout.connect(self._type_step)

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _parse_target(text: str) -> Optional[Tuple[str, int]]:
        text = text.strip()
        if not text:
            return None
        port = P.DEFAULT_PORT
        if ":" in text:
            host, _, p = text.rpartition(":")
            try:
                port = int(p)
            except ValueError:
                return None
            if not 1 <= port <= 65535:
                return None
            text = host
        try:
            P.str_to_ip(text)
        except ValueError:
            return None
        return text, port

    def _log(self, level: str, text: str) -> None:
        self.debugView.add_line(_ts(), level, LOG_COLORS.get(level, theme.MUTED), text)

    # ------------------------------------------------------------------ UI build
    def _build_ui(self) -> None:
        self.resize(1100, 720)
        self.setMinimumSize(980, 660)

        root = QWidget()
        root_lay = QHBoxLayout(root)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)
        self.setCentralWidget(root)

        # ---------------- sidebar ----------------
        side = QFrame()
        side.setObjectName("sidebar")
        side.setFixedWidth(298)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(14, 16, 12, 12)
        sv.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(6)
        self.brand = QLabel("HID")
        self.brand.setObjectName("brandMark")
        self.brandSub = QLabel("EMULATOR")
        self.brandSub.setObjectName("brandSub")
        head.addWidget(self.brand)
        head.addWidget(self.brandSub, 0, Qt.AlignBottom)
        head.addStretch(1)
        self.langBtn = QPushButton()
        self.langBtn.setObjectName("ghost")
        self.langBtn.setCursor(Qt.PointingHandCursor)
        self.langBtn.clicked.connect(self._toggle_lang)
        head.addWidget(self.langBtn)
        sv.addLayout(head)

        cap_row = QHBoxLayout()
        self.devCap = QLabel()
        self.devCap.setObjectName("caption")
        self.scanBtn = QPushButton()
        self.scanBtn.setObjectName("ghost")
        self.scanBtn.setCursor(Qt.PointingHandCursor)
        self.scanBtn.clicked.connect(self._on_scan)
        cap_row.addWidget(self.devCap)
        cap_row.addStretch(1)
        cap_row.addWidget(self.scanBtn)
        sv.addLayout(cap_row)

        self.deviceList = QListWidget()
        self.deviceList.setSelectionMode(QListWidget.SingleSelection)
        self.deviceList.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.deviceList.setContextMenuPolicy(Qt.CustomContextMenu)
        self.deviceList.currentItemChanged.connect(self._on_device_changed)
        self.deviceList.customContextMenuRequested.connect(self._device_context_menu)
        sv.addWidget(self.deviceList, 1)

        self.emptyHint = QLabel()
        self.emptyHint.setWordWrap(True)
        self.emptyHint.setAlignment(Qt.AlignCenter)
        self.emptyHint.setStyleSheet(f"color:{theme.DIM}; font-size:11px; padding:4px 8px 10px 8px;")
        sv.addWidget(self.emptyHint)

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        self.manualEdit = QLineEdit()
        self.manualEdit.setObjectName("small")
        self.manualEdit.returnPressed.connect(self._on_add_manual)
        self.addBtn = QPushButton()
        self.addBtn.setCursor(Qt.PointingHandCursor)
        self.addBtn.clicked.connect(self._on_add_manual)
        add_row.addWidget(self.manualEdit, 1)
        add_row.addWidget(self.addBtn)
        sv.addLayout(add_row)

        self.scanScopeEdit = QLineEdit()
        self.scanScopeEdit.setObjectName("small")
        self.scanScopeEdit.setToolTip("auto | 10.22.183.0/24 | 10.22.183.1-254 | 10.22.183.104")
        self.scanScopeEdit.editingFinished.connect(self._on_scan_scope_changed)
        sv.addWidget(self.scanScopeEdit)

        self.cfgNavBtn = QPushButton()
        self.cfgNavBtn.setObjectName("navBtn")
        self.cfgNavBtn.setCheckable(True)
        self.cfgNavBtn.setCursor(Qt.PointingHandCursor)
        self.cfgNavBtn.setMinimumHeight(34)
        self.cfgNavBtn.clicked.connect(self._toggle_config_page)
        sv.addWidget(self.cfgNavBtn)

        self.sideFoot = QLabel("HDL v1  /  UDP %d" % P.DEFAULT_PORT)
        self.sideFoot.setObjectName("dim")
        sv.addWidget(self.sideFoot)

        root_lay.addWidget(side)

        # ---------------- main ----------------
        self.pages = QStackedWidget()
        self.consolePage = QWidget()
        main = self.consolePage
        mv = QVBoxLayout(main)
        mv.setContentsMargins(20, 16, 20, 10)
        mv.setSpacing(12)
        self.pages.addWidget(self.consolePage)
        root_lay.addWidget(self.pages, 1)

        # top bar
        top = QHBoxLayout()
        top.setSpacing(10)
        self.titleLbl = QLabel("------")
        self.titleLbl.setObjectName("title")
        self.titleLbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.ipLbl = QLabel("")
        self.ipLbl.setStyleSheet(f"color:{theme.MUTED}; font-family:{theme.MONO}; font-size:12px;")
        top.addWidget(self.titleLbl)
        top.addWidget(self.ipLbl)
        top.addStretch(1)
        self.pillRssi = Pill("--", "muted")
        self.pillRtt = Pill("--", "muted")
        self.pillLease = Pill("--", "muted")
        self.pillState = Pill("", "muted")
        for w in (self.pillRssi, self.pillRtt, self.pillLease, self.pillState):
            top.addWidget(w)
        mv.addLayout(top)

        # action row
        act = QHBoxLayout()
        act.setSpacing(8)
        self.takeBtn = QPushButton()
        self.takeBtn.setObjectName("primary")
        self.takeBtn.setMinimumWidth(170)
        self.takeBtn.setCursor(Qt.PointingHandCursor)
        self.takeBtn.clicked.connect(self._on_take_clicked)
        self.forceBtn = QPushButton()
        self.forceBtn.setCursor(Qt.PointingHandCursor)
        self.forceBtn.clicked.connect(self._on_force_clicked)
        self.releaseAllBtn = QPushButton()
        self.releaseAllBtn.setCursor(Qt.PointingHandCursor)
        self.releaseAllBtn.clicked.connect(self._on_release_keys)
        self.menuBtn = QPushButton()
        self.menuBtn.setCursor(Qt.PointingHandCursor)
        self.menuBtn.clicked.connect(self._show_device_menu)
        act.addWidget(self.takeBtn)
        act.addWidget(self.forceBtn)
        act.addWidget(self.releaseAllBtn)
        act.addStretch(1)
        act.addWidget(self.menuBtn)
        mv.addLayout(act)

        # mode panel
        mode_panel = QFrame()
        mode_panel.setObjectName("panel")
        ml = QVBoxLayout(mode_panel)
        ml.setContentsMargins(14, 10, 14, 12)
        ml.setSpacing(8)
        self.modeCap = QLabel()
        self.modeCap.setObjectName("caption")
        ml.addWidget(self.modeCap)
        mode_row = QHBoxLayout()
        mode_row.setSpacing(8)
        self.mode_buttons: List[ModeButton] = []
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        for i in range(P.MODE_COUNT):
            btn = ModeButton("", "")
            btn.clicked.connect(lambda _=False, m=i: self._on_mode_clicked(m))
            self.mode_group.addButton(btn, i)
            self.mode_buttons.append(btn)
            mode_row.addWidget(btn, 1)
        ml.addLayout(mode_row)
        mv.addWidget(mode_panel)

        # capture panel
        cap_panel = QFrame()
        cap_panel.setObjectName("panel")
        cp = QVBoxLayout(cap_panel)
        cp.setContentsMargins(14, 10, 14, 10)
        cp.setSpacing(9)

        row1 = QHBoxLayout()
        row1.setSpacing(10)
        self.capSwitch = ToggleSwitch()
        self.capSwitch.toggled.connect(self._on_capture_toggled)
        cap_col = QVBoxLayout()
        cap_col.setSpacing(1)
        self.capTitle = QLabel()
        self.capTitle.setStyleSheet("font-weight:600; background:transparent;")
        self.capHint = QLabel()
        self.capHint.setObjectName("dim")
        cap_col.addWidget(self.capTitle)
        cap_col.addWidget(self.capHint)
        row1.addWidget(self.capSwitch, 0, Qt.AlignVCenter)
        row1.addLayout(cap_col)
        row1.addStretch(1)
        self.sensLbl = QLabel()
        self.sensLbl.setObjectName("muted")
        self.sensSlider = QSlider(Qt.Horizontal)
        self.sensSlider.setRange(20, 300)
        self.sensSlider.setFixedWidth(120)
        self.sensSlider.setCursor(Qt.PointingHandCursor)
        self.sensSlider.valueChanged.connect(self._on_sens_changed)
        self.sensVal = QLabel("1.00x")
        self.sensVal.setObjectName("mono")
        self.sensVal.setFixedWidth(42)
        self.sensVal.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        row1.addWidget(self.sensLbl)
        row1.addWidget(self.sensSlider)
        row1.addWidget(self.sensVal)
        cp.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.typeEdit = QLineEdit()
        self.typeEdit.returnPressed.connect(self._on_send_text)
        self.sendBtn = QPushButton()
        self.sendBtn.setCursor(Qt.PointingHandCursor)
        self.sendBtn.clicked.connect(self._on_send_text)
        self.invertChip = QPushButton()
        self.invertChip.setObjectName("chip")
        self.invertChip.setCheckable(True)
        self.invertChip.setCursor(Qt.PointingHandCursor)
        self.invertChip.toggled.connect(self._on_invert_toggled)
        row2.addWidget(self.typeEdit, 1)
        row2.addWidget(self.sendBtn)
        row2.addWidget(self.invertChip)
        cp.addLayout(row2)
        mv.addWidget(cap_panel)

        # log panel
        log_panel = QFrame()
        log_panel.setObjectName("panel")
        lp = QVBoxLayout(log_panel)
        lp.setContentsMargins(14, 6, 12, 10)
        lp.setSpacing(4)

        tab_row = QHBoxLayout()
        tab_row.setSpacing(0)
        self.tabInput = QPushButton()
        self.tabInput.setObjectName("tab")
        self.tabDebug = QPushButton()
        self.tabDebug.setObjectName("tab")
        for b in (self.tabInput, self.tabDebug):
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
        self.tabInput.setChecked(True)
        self.tabGroup = QButtonGroup(self)
        self.tabGroup.setExclusive(True)
        self.tabGroup.addButton(self.tabInput, 0)
        self.tabGroup.addButton(self.tabDebug, 1)
        self.tabGroup.idClicked.connect(self._on_tab_changed)
        tab_row.addWidget(self.tabInput)
        tab_row.addWidget(self.tabDebug)
        tab_row.addStretch(1)
        self.autoChip = QPushButton()
        self.autoChip.setObjectName("chip")
        self.autoChip.setCheckable(True)
        self.autoChip.setChecked(True)
        self.autoChip.setCursor(Qt.PointingHandCursor)
        self.autoChip.toggled.connect(self._on_autoscroll_toggled)
        self.verboseChip = QPushButton()
        self.verboseChip.setObjectName("chip")
        self.verboseChip.setCheckable(True)
        self.verboseChip.setCursor(Qt.PointingHandCursor)
        self.verboseChip.toggled.connect(self._on_verbose_toggled)
        self.clearBtn = QPushButton()
        self.clearBtn.setObjectName("ghost")
        self.clearBtn.setCursor(Qt.PointingHandCursor)
        self.clearBtn.clicked.connect(self._on_clear_log)
        tab_row.addWidget(self.autoChip)
        tab_row.addWidget(self.verboseChip)
        tab_row.addWidget(self.clearBtn)
        lp.addLayout(tab_row)

        self.logStack = QStackedWidget()
        self.inputView = LogView()
        self.debugView = LogView()
        self.logStack.addWidget(self.inputView)
        self.logStack.addWidget(self.debugView)
        self.logStack.setMinimumHeight(150)
        lp.addWidget(self.logStack, 1)
        mv.addWidget(log_panel, 1)

        # footer
        foot = QHBoxLayout()
        self.footLeft = QLabel()
        self.footLeft.setObjectName("dim")
        self.footRight = QLabel()
        self.footRight.setObjectName("dim")
        self.footRight.setStyleSheet(f"color:{theme.DIM}; font-family:{theme.MONO}; font-size:11px;")
        foot.addWidget(self.footLeft)
        foot.addStretch(1)
        foot.addWidget(self.footRight)
        mv.addLayout(foot)

    def _connect(self) -> None:
        self.net.log.connect(self._on_net_log)
        self.net.devicesChanged.connect(self._rebuild_device_list)
        self.net.stateChanged.connect(self._update_state)
        self.net.controlLost.connect(self._on_control_lost)
        self.net.controlGained.connect(self._on_control_gained)
        self.hookLog.connect(self._on_hook_log)
        self.panicSignal.connect(self._on_panic)
        self.cfg.log.connect(self._on_cfg_log)
        self.cfg.busyChanged.connect(self._on_cfg_busy)
        self.cfg.identified.connect(self._on_cfg_identified)
        self.cfg.identifyFailed.connect(self._on_cfg_identify_failed)
        self.cfg.configRead.connect(self._on_cfg_read)
        self.cfg.configSaved.connect(self._on_cfg_saved)
        self.cfg.failed.connect(self._on_cfg_failed)

    def _restore_state(self) -> None:
        s = self.settings
        self.autoChip.setChecked(s.value("autoscroll", True, bool))
        self.verboseChip.setChecked(s.value("verbose", False, bool))
        self.invertChip.setChecked(s.value("invert", False, bool))
        sens = int(s.value("sens", 100, int))
        self.sensSlider.setValue(sens)
        self.sensVal.setText("%.2fx" % (sens / 100.0))
        scope = str(s.value("scan_scope", "auto", str) or "auto").strip() or "auto"
        self.scanScopeEdit.setText(scope)
        self.net.set_scan_scope(scope)
        self._last_uid_pending = None

    # ------------------------------------------------------------------ i18n
    def _toggle_lang(self) -> None:
        self.tr_.lang = "zh" if self.tr_.lang == "en" else "en"
        self.settings.setValue("lang", self.tr_.lang)
        self._retranslate()

    def _retranslate(self) -> None:
        t = self.tr_
        self.setWindowTitle(t.tr("app_name"))
        self.langBtn.setText(t.tr("lang_toggle"))
        self.devCap.setText(t.tr("devices"))
        self.scanBtn.setText(t.tr("scan"))
        self.emptyHint.setText(t.tr("no_devices") + "\n" + t.tr("no_devices_hint"))
        self.manualEdit.setPlaceholderText(t.tr("manual_ph"))
        self.scanScopeEdit.setPlaceholderText(t.tr("scan_scope_ph"))
        self.addBtn.setText(t.tr("add"))
        self.sideFoot.setText("HDL v1  /  UDP %d" % P.DEFAULT_PORT)
        self.takeBtn.setText(t.tr("take_control"))
        self.forceBtn.setText(t.tr("force"))
        self.releaseAllBtn.setText(t.tr("release_keys"))
        self.menuBtn.setText(t.tr("device_menu"))
        self.modeCap.setText(t.tr("work_mode"))
        for i, btn in enumerate(self.mode_buttons):
            btn.title = t.tr("mode_%d" % i)
            btn.subtitle = t.tr("mode_%d_sub" % i)
            btn.update()
        self.capTitle.setText(t.tr("capture"))
        self.sensLbl.setText(t.tr("sensitivity"))
        self.typeEdit.setPlaceholderText(t.tr("type_ph"))
        self.sendBtn.setText(t.tr("send"))
        self.invertChip.setText(t.tr("invert_scroll"))
        self.tabInput.setText(t.tr("tab_input"))
        self.tabDebug.setText(t.tr("tab_debug"))
        self.autoChip.setText(t.tr("autoscroll"))
        self.verboseChip.setText(t.tr("verbose"))
        self.clearBtn.setText(t.tr("clear"))
        self.cfgNavBtn.setText(t.tr("cfg_nav_back") if self._on_config_page() else t.tr("cfg_nav"))
        if self.configPage is not None:
            self._retranslate_config()
            self._update_cfg_ui()
        self._rebuild_device_list()
        self._update_state()

    # ------------------------------------------------------------------ logs
    def _on_net_log(self, level: str, text: str) -> None:
        self._log(level, text)

    def _on_hook_log(self, level: str, text: str) -> None:
        if level == "IN":
            self.inputView.add_input(_ts(), text)
        else:
            self._log(level, text)

    def _on_clear_log(self) -> None:
        if self.logStack.currentIndex() == 0:
            self.inputView.clear()
        else:
            self.debugView.clear()

    def _on_tab_changed(self, idx: int) -> None:
        self.logStack.setCurrentIndex(idx)

    def _on_autoscroll_toggled(self, checked: bool) -> None:
        self.inputView.set_auto_scroll(checked)
        self.debugView.set_auto_scroll(checked)
        self.settings.setValue("autoscroll", checked)

    def _on_verbose_toggled(self, checked: bool) -> None:
        self.net.verbose_hid = checked
        self.settings.setValue("verbose", checked)

    # ------------------------------------------------------------------ devices
    def _rebuild_device_list(self) -> None:
        if not hasattr(self, "deviceList"):
            return
        self._list_updating = True
        self.deviceList.clear()
        net = self.net
        t = self.tr_
        real = sorted(net.devices.values(), key=lambda d: (not net.is_online(d.uid), d.uid))
        items = []
        for d in real:
            online = net.is_online(d.uid)
            if not online:
                dot, state = theme.DIM, t.tr("offline")
            elif net.controlled and net.target_uid == d.uid:
                dot, state = theme.ACCENT, t.tr("live")
            elif d.ctrl:
                dot, state = theme.WARN, t.tr("busy")
            else:
                dot, state = theme.OK, t.tr("free")
            title = d.host if d.host else P.format_uid(d.uid)
            sub = "%s  ·  %s:%d" % (P.format_uid(d.uid), d.ip, d.port)
            items.append((("uid", d.uid), title, sub, P.mode_name(d.mode), state, dot))
        for ip, port in net.manual:
            if any(d.ip == ip and d.port == port for d in net.devices.values()):
                continue
            items.append((("manual", ip, port), "MANUAL", "%s:%d" % (ip, port),
                          "UDP", t.tr("no_response"), theme.DIM))

        selected_item = None
        for data, title, sub, tag, state, dot in items:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, data)
            item.setSizeHint(QSize(0, 58))
            self.deviceList.addItem(item)
            row = DeviceRow(title, sub, tag, state, dot)
            self.deviceList.setItemWidget(item, row)
            # selection matching
            if net.target_uid is not None and data[0] == "uid" and data[1] == net.target_uid:
                selected_item = item
            elif net.target_uid is None and data[0] == "manual" and \
                    (data[1], data[2]) == (net.target_ip, net.target_port):
                selected_item = item
        if selected_item is not None:
            self.deviceList.setCurrentItem(selected_item)
        self.emptyHint.setVisible(len(items) == 0)
        self._list_updating = False
        # restore last used device once it shows up
        if self._pending_last_uid is not None and self.net.target_ip is None and \
                self._pending_last_uid in net.devices and net.is_online(self._pending_last_uid):
            uid = self._pending_last_uid
            self._pending_last_uid = None
            self.net.select_target(uid=uid)

    def _on_device_changed(self, current: Optional[QListWidgetItem], _prev) -> None:
        if self._list_updating or current is None:
            return
        self._stop_capture()
        data = current.data(Qt.UserRole)
        if data[0] == "uid":
            self.net.select_target(uid=data[1])
            self.settings.setValue("last_uid", "%08X" % data[1])
        else:
            self.net.select_target(ip=data[1], port=data[2])
        self._update_state()

    def _on_scan(self) -> None:
        self.net.scan_now()
        self.net.ping_target()
        self.debugView.add_line(_ts(), "INFO", LOG_COLORS["INFO"], "Scan triggered")

    def _on_scan_scope_changed(self) -> None:
        scope = self.scanScopeEdit.text().strip() or "auto"
        if scope != self.scanScopeEdit.text():
            self.scanScopeEdit.setText(scope)
        self.settings.setValue("scan_scope", scope)
        self.net.set_scan_scope(scope)
        self._log("INFO", "Scan scope: %s" % scope)

    def _on_add_manual(self) -> None:
        parsed = self._parse_target(self.manualEdit.text())
        if not parsed:
            self._log("WARN", "Invalid address: %s" % self.manualEdit.text().strip())
            return
        if parsed not in self.manual:
            self.manual.append(parsed)
            self._save_manual()
        self.manualEdit.clear()
        self._log("INFO", "Manual target added: %s:%d" % parsed)
        self.net.set_manual(self.manual)
        # select it right away
        self.net.select_target(ip=parsed[0], port=parsed[1])
        self._rebuild_device_list()
        self._update_state()

    def _save_manual(self) -> None:
        self.settings.setValue("manual", ["%s:%d" % e for e in self.manual])

    def _device_context_menu(self, pos) -> None:
        item = self.deviceList.itemAt(pos)
        if item is None:
            return
        data = item.data(Qt.UserRole)
        menu = QMenu(self)
        if data[0] == "manual":
            act = QAction(self.tr_.tr("remove_manual"), self)
            act.triggered.connect(lambda: self._remove_manual(data[1], data[2]))
            menu.addAction(act)
        else:
            d = self.net.devices.get(data[1])
            a_copy = QAction(self.tr_.tr("copy_addr"), self)
            a_copy.setEnabled(d is not None)
            a_copy.triggered.connect(lambda: self._copy_text("%s:%d" % (d.ip, d.port)))
            a_forget = QAction(self.tr_.tr("forget"), self)
            a_forget.triggered.connect(lambda: self._forget_device(data[1]))
            menu.addAction(a_copy)
            menu.addAction(a_forget)
        menu.exec(self.deviceList.mapToGlobal(pos))

    def _copy_text(self, text: str) -> None:
        QGuiApplication.clipboard().setText(text)
        self._log("INFO", "Copied: %s" % text)

    def _forget_device(self, uid: int) -> None:
        if self._capturing:
            self._stop_capture()
        self.net.forget_device(uid)
        self._rebuild_device_list()
        self._update_state()

    def _remove_manual(self, ip: str, port: int) -> None:
        self.manual = [e for e in self.manual if e != (ip, port)]
        self._save_manual()
        self.net.remove_manual(ip, port)
        if self.net.target_ip == ip and self.net.target_port == port and self.net.target_uid is None:
            self.net.select_target(uid=None, ip=None)
        self._rebuild_device_list()
        self._update_state()

    # ------------------------------------------------------------------ state
    def _target_online(self) -> bool:
        d = self.net.info
        return bool(d and self.net.is_online(d.uid))

    def _update_state(self) -> None:
        if not hasattr(self, "pillState"):
            return
        net = self.net
        t = self.tr_
        d = net.info
        target = net.target_ip is not None
        online = self._target_online()

        self.titleLbl.setText(((d.host if d.host else P.format_uid(d.uid)) if d else "------"))
        if target and d:
            self.ipLbl.setText("%s  %s:%d" % (P.format_uid(d.uid), net.target_ip, net.target_port))
        elif target:
            self.ipLbl.setText("%s:%d" % (net.target_ip, net.target_port))
        else:
            self.ipLbl.setText("")

        if not target:
            self.pillState.setText(t.tr("none_state"))
            self.pillState.set_tone("muted")
        elif net.controlled:
            self.pillState.setText(t.tr("live_state"))
            self.pillState.set_tone("ok")
        elif online and d and d.ctrl:
            self.pillState.setText(t.tr("busy_state"))
            self.pillState.set_tone("warn")
        elif online:
            self.pillState.setText(t.tr("ready"))
            self.pillState.set_tone("accent")
        else:
            self.pillState.setText(t.tr("offline_state"))
            self.pillState.set_tone("err")

        # pills
        if d and online:
            self.pillRssi.setText("%s %d dBm" % (t.tr("rssi"), d.rssi))
            self.pillRssi.set_tone("muted")
            self.pillRtt.setText("%s %d ms" % (t.tr("rtt"), int(max(0, d.rtt_ms))))
            self.pillRtt.set_tone("muted")
        else:
            self.pillRssi.setText("%s --" % t.tr("rssi"))
            self.pillRssi.set_tone("muted")
            self.pillRtt.setText("%s --" % t.tr("rtt"))
            self.pillRtt.set_tone("muted")
        if net.controlled:
            remain = max(0.0, net.lease_deadline - time.monotonic())
            self.pillLease.setText("%s %.1fs" % (t.tr("lease"), remain))
            self.pillLease.set_tone("ok" if remain > 1.5 else "warn")
        else:
            self.pillLease.setText("%s --" % t.tr("lease"))
            self.pillLease.set_tone("muted")

        # actions
        can_take = target and online and not net.controlled and d is not None and not d.ctrl
        self.takeBtn.setEnabled(bool(net.controlled or can_take))
        self.takeBtn.setText(t.tr("release_control") if net.controlled else t.tr("take_control"))
        self.takeBtn.setObjectName("" if net.controlled else "primary")
        self.takeBtn.style().unpolish(self.takeBtn)
        self.takeBtn.style().polish(self.takeBtn)

        self.forceBtn.setVisible(bool(target and online and d and d.ctrl and not net.controlled))
        self.forceBtn.setEnabled(bool(target and online and not net.controlled))
        self.releaseAllBtn.setEnabled(net.controlled)
        self.menuBtn.setEnabled(bool(target and online))

        # modes
        mode = d.mode if d else -1
        if net.expected_mode is not None:
            mode = net.expected_mode
        can_mode = bool(target and online and (net.controlled or (d and not d.ctrl)))
        for i, btn in enumerate(self.mode_buttons):
            btn.setEnabled(can_mode and net.expected_mode is None)
            btn.setChecked(i == mode)
            btn.update()

        # capture
        capture_ok = self.capture is not None and net.controlled and d is not None and d.mode != P.MODE_CUSTOM
        self.capSwitch.blockSignals(True)
        self.capSwitch.setChecked(self._capturing)
        self.capSwitch.setEnabled(capture_ok)
        self.capSwitch.blockSignals(False)
        if self.capture is None:
            self.capHint.setText(t.tr("capture_unavailable"))
        elif self._capturing:
            self.capHint.setText(t.tr("capture_on") + "  /  " + t.tr("capture_hint"))
        else:
            self.capHint.setText(t.tr("capture_off") + "  /  " + t.tr("capture_hint"))

        kb_ok = net.controlled and d is not None and d.mode in P.MODE_ALLOWS_KB
        self.typeEdit.setEnabled(kb_ok)
        self.sendBtn.setEnabled(kb_ok)

        # footer
        if target:
            self.footLeft.setText("HDL v1  /  42010  /  %s %d ms" % (
                P.format_uid(d.uid) if d else "----", int(max(0.0, d.rtt_ms)) if d else 0))
        else:
            self.footLeft.setText("HDL v1  /  42010")
        self.footRight.setText("KB %d   MS %d   RX %d" % (net.kb_tx, net.ms_tx, net.rx_packets))

    def _tick(self) -> None:
        net = self.net
        if net.controlled:
            remain = max(0.0, net.lease_deadline - time.monotonic())
            self.pillLease.setText("%s %.1fs" % (self.tr_.tr("lease"), remain))
            self.pillLease.set_tone("ok" if remain > 1.5 else "warn")
        self.footRight.setText("KB %d   MS %d   RX %d" % (net.kb_tx, net.ms_tx, net.rx_packets))

    # ------------------------------------------------------------------ control
    def _on_take_clicked(self) -> None:
        if self.net.controlled:
            self._stop_capture()
            self.net.release()
        else:
            self.net.claim(force=False)

    def _on_force_clicked(self) -> None:
        self.net.claim(force=True)

    def _on_release_keys(self) -> None:
        self.net.release_all()
        self.inputView.add_input(_ts(), "RELEASE ALL")
        self._update_state()

    def _on_control_gained(self) -> None:
        self._update_state()
        d = self.net.info
        if self.capture is not None and d is not None and d.mode != P.MODE_CUSTOM:
            self._start_capture()

    def _on_control_lost(self, reason: str) -> None:
        self._stop_capture()
        self._log("WARN", "Control lost: %s" % reason)
        self._type_queue.clear()
        self.type_timer.stop()
        self._update_state()

    def _on_panic(self) -> None:
        if self.net.controlled:
            self._stop_capture()
            self.net.release()
            self._log("INFO", "Panic release (Ctrl+Alt+F12)")

    def _start_capture(self) -> None:
        if self.capture is None or self._capturing:
            return
        try:
            self.capture.set_guard_window(int(self.winId()))
            self.capture.start()
            self._capturing = True
            self._log("INFO", "Input capture started")
        except Exception as exc:
            self._log("ERR", "Capture start failed: %s" % exc)
        self._update_state()

    def _stop_capture(self) -> None:
        if self.capture is not None and self._capturing:
            try:
                self.capture.stop()
            except Exception:
                pass
            self._capturing = False
            self._log("INFO", "Input capture stopped")
        if hasattr(self, "capSwitch"):
            self._update_state()

    def _on_capture_toggled(self, checked: bool) -> None:
        if checked:
            if not self.net.controlled:
                self._update_state()
                return
            self._start_capture()
        else:
            self._stop_capture()

    # ------------------------------------------------------------------ capture callbacks (worker threads)
    def _cb_kb(self, report: bytes) -> None:
        self.net.send_kb(report)

    def _cb_move(self, dx: int, dy: int) -> None:
        if self.capture is not None:
            self.net.send_mouse_rel(self.capture.buttons, dx, dy, 0)

    def _cb_buttons(self, buttons: int) -> None:
        self.net.send_mouse_rel(buttons, 0, 0, 0)

    def _cb_wheel(self, wheel: int) -> None:
        if self.capture is not None:
            self.net.send_mouse_rel(self.capture.buttons, 0, 0, wheel)

    def _cb_panic(self) -> None:
        self.panicSignal.emit()

    def _cb_hook_log(self, level: str, text: str) -> None:
        self.hookLog.emit(level, text)

    # ------------------------------------------------------------------ modes / device menu
    def _on_mode_clicked(self, mode: int) -> None:
        self.net.set_mode(mode)
        self._update_state()

    def _show_device_menu(self) -> None:
        t = self.tr_
        net = self.net
        d = net.info
        menu = QMenu(self)
        a_cfg = QAction(t.tr("net_cfg"), self)
        a_cfg.setEnabled(net.controlled and self._target_online())
        a_cfg.triggered.connect(self._on_device_net)
        a_reboot = QAction(t.tr("reboot"), self)
        a_reboot.setEnabled(net.controlled and self._target_online())
        a_reboot.triggered.connect(self._on_reboot)
        a_factory = QAction(t.tr("factory"), self)
        a_factory.setEnabled(net.controlled and self._target_online())
        a_factory.triggered.connect(self._on_factory)
        menu.addAction(a_cfg)
        menu.addSeparator()
        menu.addAction(a_reboot)
        menu.addAction(a_factory)
        pos = self.menuBtn.mapToGlobal(self.menuBtn.rect().bottomLeft())
        menu.exec(pos)

    def _confirm(self, text: str) -> bool:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.NoIcon)
        box.setText(text)
        yes = box.addButton(self.tr_.tr("btn_yes"), QMessageBox.AcceptRole)
        box.addButton(self.tr_.tr("btn_no"), QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton() is yes

    def _on_device_net(self) -> None:
        dlg = DeviceNetDialog(self, self.tr_)
        if dlg.exec() == QDialog.Accepted:
            ssid, pw = dlg.values()
            if not ssid:
                self._log("WARN", "SSID cannot be empty")
                return
            self.net.set_config(ssid, pw, reboot=True)
            self._stop_capture()

    def _on_reboot(self) -> None:
        if self._confirm(self.tr_.tr("confirm_reboot")):
            self._stop_capture()
            self.net.reboot()

    def _on_factory(self) -> None:
        if self._confirm(self.tr_.tr("confirm_factory")):
            self._stop_capture()
            self.net.factory_reset()

    # ------------------------------------------------------------------ typing pad
    def _on_send_text(self) -> None:
        text = self.typeEdit.text()
        if not text or not self.net.controlled:
            return
        self._type_queue = deque(hidmap.report_for_text(text))
        self.typeEdit.clear()
        self.inputView.add_input(_ts(), "TYPE %s" % text)
        if not self.type_timer.isActive():
            self.type_timer.start()

    def _type_step(self) -> None:
        if not self._type_queue or not self.net.controlled:
            self._type_queue.clear()
            self.type_timer.stop()
            return
        self.net.send_kb(self._type_queue.popleft())
        if not self._type_queue:
            self.type_timer.stop()

    def _on_sens_changed(self, value: int) -> None:
        self.sensVal.setText("%.2fx" % (value / 100.0))
        if self.capture is not None:
            self.capture.sensitivity = value / 100.0
        self.settings.setValue("sens", value)

    def _on_invert_toggled(self, checked: bool) -> None:
        if self.capture is not None:
            self.capture.invert_scroll = checked
        self.settings.setValue("invert", checked)

    # ------------------------------------------------------------------ device configuration (serial)
    def _on_config_page(self) -> bool:
        return self.configPage is not None and self.pages.currentWidget() is self.configPage

    def _toggle_config_page(self) -> None:
        if self._on_config_page():
            self._leave_config_page()
        else:
            self._enter_config_page()

    def _enter_config_page(self) -> None:
        if self.configPage is None:
            self.configPage = self._build_config_page()
            self.pages.addWidget(self.configPage)
        self.pages.setCurrentWidget(self.configPage)
        self.cfgNavBtn.setChecked(True)
        self.cfgNavBtn.setText(self.tr_.tr("cfg_nav_back"))
        self._retranslate_config()
        self._cfg_refresh_ports()
        self._update_cfg_ui()

    def _leave_config_page(self) -> None:
        self._cfg_unlock()
        self.pages.setCurrentWidget(self.consolePage)
        self.cfgNavBtn.setChecked(False)
        self.cfgNavBtn.setText(self.tr_.tr("cfg_nav"))

    def _build_config_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("cfgPage")
        v = QVBoxLayout(page)
        v.setContentsMargins(20, 14, 20, 10)
        v.setSpacing(10)

        head = QHBoxLayout()
        self.cfgTitle = QLabel()
        self.cfgTitle.setObjectName("pageTitle")
        self.cfgBackBtn = QPushButton()
        self.cfgBackBtn.setObjectName("ghost")
        self.cfgBackBtn.setCursor(Qt.PointingHandCursor)
        self.cfgBackBtn.clicked.connect(self._leave_config_page)
        head.addWidget(self.cfgTitle)
        head.addStretch(1)
        head.addWidget(self.cfgBackBtn)
        v.addLayout(head)

        # serial port panel
        p1 = QFrame()
        p1.setObjectName("panel")
        l1 = QVBoxLayout(p1)
        l1.setContentsMargins(14, 12, 14, 12)
        l1.setSpacing(8)
        self.cfgSerialCap = QLabel()
        self.cfgSerialCap.setObjectName("caption")
        l1.addWidget(self.cfgSerialCap)
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self.cfgPortCombo = QComboBox()
        self.cfgPortCombo.setEditable(True)
        self.cfgPortCombo.setInsertPolicy(QComboBox.NoInsert)
        self.cfgPortCombo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.cfgPortCombo.setMinimumHeight(34)
        self.cfgPortCombo.lineEdit().setPlaceholderText("COM3")
        self.cfgRefreshBtn = QPushButton()
        self.cfgRefreshBtn.setCursor(Qt.PointingHandCursor)
        self.cfgRefreshBtn.clicked.connect(self._cfg_refresh_ports)
        self.cfgIdentifyBtn = QPushButton()
        self.cfgIdentifyBtn.setObjectName("primary")
        self.cfgIdentifyBtn.setCursor(Qt.PointingHandCursor)
        self.cfgIdentifyBtn.clicked.connect(self._cfg_on_identify)
        r1.addWidget(self.cfgPortCombo, 1)
        r1.addWidget(self.cfgRefreshBtn)
        r1.addWidget(self.cfgIdentifyBtn)
        l1.addLayout(r1)
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.cfgStatusDot = StatusDot(theme.DIM, 9)
        self.cfgStatusLbl = QLabel()
        self.cfgStatusLbl.setWordWrap(True)
        self.cfgStatusLbl.setStyleSheet(f"color:{theme.MUTED}; font-size:11px;")
        self.cfgUnlockBtn = QPushButton()
        self.cfgUnlockBtn.setCursor(Qt.PointingHandCursor)
        self.cfgUnlockBtn.clicked.connect(self._cfg_unlock)
        r2.addWidget(self.cfgStatusDot, 0, Qt.AlignTop)
        r2.addWidget(self.cfgStatusLbl, 1)
        r2.addWidget(self.cfgUnlockBtn)
        l1.addLayout(r2)
        v.addWidget(p1)

        # form panel
        p2 = QFrame()
        p2.setObjectName("panel")
        l2 = QVBoxLayout(p2)
        l2.setContentsMargins(14, 10, 14, 10)
        l2.setSpacing(8)
        self.cfgFormCap = QLabel()
        self.cfgFormCap.setObjectName("caption")
        l2.addWidget(self.cfgFormCap)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        self.cfgUidLbl = self._cfg_label()
        self.cfgHostLbl = self._cfg_label()
        self.cfgSsidLbl = self._cfg_label()
        self.cfgPassLbl = self._cfg_label()
        self.cfgNetLbl = self._cfg_label()
        self.cfgIpLbl = self._cfg_label()
        self.cfgGwLbl = self._cfg_label()
        self.cfgUidEdit = QLineEdit()
        self.cfgUidEdit.setObjectName("small")
        self.cfgUidEdit.setMaxLength(12)
        self.cfgRandomBtn = QPushButton()
        self.cfgRandomBtn.setCursor(Qt.PointingHandCursor)
        self.cfgRandomBtn.clicked.connect(self._cfg_random_uid)
        uid_row = QHBoxLayout()
        uid_row.setSpacing(6)
        uid_row.addWidget(self.cfgUidEdit, 1)
        uid_row.addWidget(self.cfgRandomBtn)
        self.cfgHostEdit = QLineEdit()
        self.cfgHostEdit.setMaxLength(16)
        self.cfgSsidEdit = QLineEdit()
        self.cfgSsidEdit.setMaxLength(32)
        self.cfgPassEdit = QLineEdit()
        self.cfgPassEdit.setMaxLength(64)
        self.cfgPassEdit.setEchoMode(QLineEdit.Password)
        self.cfgNetCombo = QComboBox()
        self.cfgNetCombo.setMinimumHeight(30)
        self.cfgNetCombo.currentIndexChanged.connect(self._on_cfg_net_mode_changed)
        self.cfgIpEdit = QLineEdit()
        self.cfgIpEdit.setMaxLength(15)
        self.cfgMaskEdit = QLineEdit()
        self.cfgMaskEdit.setMaxLength(15)
        self.cfgGwEdit = QLineEdit()
        self.cfgGwEdit.setMaxLength(15)
        self.cfgDnsEdit = QLineEdit()
        self.cfgDnsEdit.setMaxLength(15)
        ip_row = QHBoxLayout()
        ip_row.setSpacing(8)
        ip_row.addWidget(self.cfgIpEdit, 1)
        ip_row.addWidget(self.cfgMaskEdit, 1)
        gw_row = QHBoxLayout()
        gw_row.setSpacing(8)
        gw_row.addWidget(self.cfgGwEdit, 1)
        gw_row.addWidget(self.cfgDnsEdit, 1)
        grid.addWidget(self.cfgUidLbl, 0, 0)
        grid.addLayout(uid_row, 0, 1)
        grid.addWidget(self.cfgHostLbl, 1, 0)
        grid.addWidget(self.cfgHostEdit, 1, 1)
        grid.addWidget(self.cfgSsidLbl, 2, 0)
        grid.addWidget(self.cfgSsidEdit, 2, 1)
        grid.addWidget(self.cfgPassLbl, 3, 0)
        grid.addWidget(self.cfgPassEdit, 3, 1)
        grid.addWidget(self.cfgNetLbl, 4, 0)
        grid.addWidget(self.cfgNetCombo, 4, 1)
        grid.addWidget(self.cfgIpLbl, 5, 0)
        grid.addLayout(ip_row, 5, 1)
        grid.addWidget(self.cfgGwLbl, 6, 0)
        grid.addLayout(gw_row, 6, 1)
        grid.setColumnStretch(1, 1)
        l2.addLayout(grid)

        for w in (self.cfgUidEdit, self.cfgHostEdit, self.cfgSsidEdit, self.cfgPassEdit,
                  self.cfgIpEdit, self.cfgMaskEdit, self.cfgGwEdit, self.cfgDnsEdit):
            w.setMinimumHeight(34)
            w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.cfgNetCombo.setMinimumHeight(34)
        self.cfgNetCombo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.cfgReadBtn = QPushButton()
        self.cfgReadBtn.setCursor(Qt.PointingHandCursor)
        self.cfgReadBtn.clicked.connect(self._cfg_on_read)
        self.cfgSaveBtn = QPushButton()
        self.cfgSaveBtn.setCursor(Qt.PointingHandCursor)
        self.cfgSaveBtn.clicked.connect(lambda: self._cfg_on_save(False))
        self.cfgSaveRebootBtn = QPushButton()
        self.cfgSaveRebootBtn.setObjectName("primary")
        self.cfgSaveRebootBtn.setCursor(Qt.PointingHandCursor)
        self.cfgSaveRebootBtn.clicked.connect(lambda: self._cfg_on_save(True))
        row.addWidget(self.cfgReadBtn)
        row.addStretch(1)
        row.addWidget(self.cfgSaveBtn)
        row.addWidget(self.cfgSaveRebootBtn)
        l2.addLayout(row)
        self.cfgHintLbl = QLabel()
        self.cfgHintLbl.setObjectName("dim")
        self.cfgHintLbl.setWordWrap(True)
        l2.addWidget(self.cfgHintLbl)
        v.addWidget(p2)

        # serial log panel
        p3 = QFrame()
        p3.setObjectName("panel")
        l3 = QVBoxLayout(p3)
        l3.setContentsMargins(14, 8, 12, 10)
        l3.setSpacing(4)
        lrow = QHBoxLayout()
        self.cfgLogCap = QLabel()
        self.cfgLogCap.setObjectName("caption")
        self.cfgLogClearBtn = QPushButton()
        self.cfgLogClearBtn.setObjectName("ghost")
        self.cfgLogClearBtn.setCursor(Qt.PointingHandCursor)
        self.cfgLogClearBtn.clicked.connect(lambda: self.cfgLogView.clear())
        lrow.addWidget(self.cfgLogCap)
        lrow.addStretch(1)
        lrow.addWidget(self.cfgLogClearBtn)
        l3.addLayout(lrow)
        self.cfgLogView = LogView()
        self.cfgLogView.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.cfgLogView.setMinimumHeight(110)
        l3.addWidget(self.cfgLogView, 1)
        v.addWidget(p3, 1)

        # scroll container: the form must never be squeezed / clipped on small
        # screens or high DPI scaling
        scroll = QScrollArea()
        scroll.setObjectName("cfgScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def _cfg_label(self) -> QLabel:
        lab = QLabel()
        lab.setObjectName("muted")
        lab.setMinimumWidth(110)
        return lab

    def _retranslate_config(self) -> None:
        if self.configPage is None:
            return
        t = self.tr_
        self.cfgTitle.setText(t.tr("cfg_title"))
        self.cfgBackBtn.setText(t.tr("cfg_back"))
        self.cfgSerialCap.setText(t.tr("cfg_serial_port"))
        self.cfgRefreshBtn.setText(t.tr("cfg_refresh"))
        self.cfgIdentifyBtn.setText(t.tr("cfg_identify"))
        self.cfgUnlockBtn.setText(t.tr("cfg_unlock"))
        self.cfgPortCombo.lineEdit().setPlaceholderText("COM3 / /dev/ttyUSB0")
        self.cfgFormCap.setText(t.tr("cfg_settings"))
        self.cfgUidLbl.setText(t.tr("cfg_uid"))
        self.cfgUidEdit.setPlaceholderText(t.tr("cfg_uid_ph"))
        self.cfgRandomBtn.setText(t.tr("cfg_random"))
        self.cfgHostLbl.setText(t.tr("cfg_host"))
        self.cfgHostEdit.setPlaceholderText(t.tr("cfg_host_ph"))
        self.cfgSsidLbl.setText(t.tr("cfg_ssid"))
        self.cfgPassLbl.setText(t.tr("cfg_pass"))
        self.cfgNetLbl.setText(t.tr("cfg_net"))
        self.cfgIpLbl.setText(t.tr("cfg_ip_mask"))
        self.cfgGwLbl.setText(t.tr("cfg_gw_dns"))
        cur = self.cfgNetCombo.currentIndex()
        self.cfgNetCombo.blockSignals(True)
        self.cfgNetCombo.clear()
        self.cfgNetCombo.addItem(t.tr("cfg_net_dhcp"))
        self.cfgNetCombo.addItem(t.tr("cfg_net_static"))
        self.cfgNetCombo.setCurrentIndex(cur if cur in (0, 1) else 0)
        self.cfgNetCombo.blockSignals(False)
        self.cfgIpEdit.setPlaceholderText(t.tr("cfg_ip_ph"))
        self.cfgMaskEdit.setPlaceholderText(t.tr("cfg_mask_ph"))
        self.cfgGwEdit.setPlaceholderText(t.tr("cfg_gw_ph"))
        self.cfgDnsEdit.setPlaceholderText(t.tr("cfg_dns_ph"))
        self.cfgReadBtn.setText(t.tr("cfg_read"))
        self.cfgSaveBtn.setText(t.tr("cfg_save"))
        self.cfgSaveRebootBtn.setText(t.tr("cfg_save_reboot"))
        self.cfgLogCap.setText(t.tr("cfg_log"))
        self.cfgLogClearBtn.setText(t.tr("clear"))

    def _cfg_log(self, level: str, text: str) -> None:
        self.cfgLogView.add_line(_ts(), level, LOG_COLORS.get(level, theme.MUTED), text)

    def _cfg_refresh_ports(self) -> None:
        if self.configPage is None:
            return
        current = self._cfg_selected_port()
        self.cfgPortCombo.clear()
        ports = SerialConfigClient.available_ports()
        for dev, desc in ports:
            self.cfgPortCombo.addItem(desc, dev)
        if current:
            idx = self.cfgPortCombo.findData(current)
            if idx >= 0:
                self.cfgPortCombo.setCurrentIndex(idx)
            else:
                self.cfgPortCombo.setEditText(current)
        else:
            self.cfgPortCombo.setCurrentIndex(-1 if not ports else 0)
            if not ports:
                self.cfgPortCombo.setEditText("")
        self._update_cfg_ui()

    def _cfg_selected_port(self) -> str:
        idx = self.cfgPortCombo.currentIndex()
        if idx >= 0 and self.cfgPortCombo.currentText() == self.cfgPortCombo.itemText(idx):
            data = self.cfgPortCombo.itemData(idx)
            return str(data) if data else ""
        text = self.cfgPortCombo.currentText().strip()
        if "  -  " in text:
            text = text.split("  -  ")[0].strip()
        return text

    def _cfg_set_msg(self, text: str, error: bool = False) -> None:
        self._cfg_msg = text
        self._cfg_msg_error = error

    def _cfg_reset_lock(self) -> None:
        self._cfg_locked = False
        self._cfg_info = {}
        self._cfg_msg = ""
        self._cfg_msg_error = False
        if self.cfg.is_open():
            self.cfg.close()

    def _cfg_unlock(self) -> None:
        self._cfg_locked = False
        self._cfg_info = {}
        self._cfg_msg = ""
        self._cfg_msg_error = False
        self._cfg_net_supported = False
        if self.cfg.is_open():
            self.cfg.close()
        self._update_cfg_ui()

    def _cfg_on_identify(self) -> None:
        if self._cfg_busy:
            return
        port = self._cfg_selected_port()
        if not port:
            self._cfg_set_msg(self.tr_.tr("cfg_err_port"), True)
            self._update_cfg_ui()
            return
        self._cfg_reset_lock()
        if not self.cfg.open_port(port):
            self._cfg_set_msg("open failed: %s" % port, True)
            self._update_cfg_ui()
            return
        self._cfg_set_msg("", False)
        self.cfg.identify_async()
        self._update_cfg_ui()

    def _cfg_random_uid(self) -> None:
        v = 0
        while v == 0:
            v = random.getrandbits(32)
        self.cfgUidEdit.setText("%08X" % v)

    def _cfg_fill_fields(self, cfg: dict) -> None:
        if cfg.get("uid_text"):
            self.cfgUidEdit.setText(str(cfg["uid_text"]))
        if "host" in cfg:
            self.cfgHostEdit.setText(str(cfg.get("host", "")))
        if "ssid" in cfg:
            self.cfgSsidEdit.setText(str(cfg.get("ssid", "")))
        if "pass" in cfg:
            self.cfgPassEdit.setText(str(cfg.get("pass", "")))
        if cfg.get("net_supported"):
            self._cfg_net_supported = True
            if cfg.get("net_mode") == "static":
                self.cfgNetCombo.blockSignals(True)
                self.cfgNetCombo.setCurrentIndex(1)
                self.cfgNetCombo.blockSignals(False)
                if cfg.get("ip"):
                    self.cfgIpEdit.setText(str(cfg["ip"]))
                if cfg.get("mask"):
                    self.cfgMaskEdit.setText(str(cfg["mask"]))
                if "gw" in cfg:
                    self.cfgGwEdit.setText(str(cfg.get("gw", "")))
                if "dns" in cfg:
                    dns = str(cfg.get("dns", ""))
                    self.cfgDnsEdit.setText("" if dns in ("0.0.0.0", "") else dns)
            else:
                self.cfgNetCombo.blockSignals(True)
                self.cfgNetCombo.setCurrentIndex(0)
                self.cfgNetCombo.blockSignals(False)
                # keep any typed static values for quick switching back
                if not self.cfgMaskEdit.text().strip():
                    self.cfgMaskEdit.setText("255.255.255.0")

    def _on_cfg_net_mode_changed(self, _index: int) -> None:
        if self.cfgNetCombo.currentIndex() == 1 and not self.cfgMaskEdit.text().strip():
            self.cfgMaskEdit.setText("255.255.255.0")
        self._update_cfg_ui()

    def _cfg_on_read(self) -> None:
        if not self._cfg_locked or self._cfg_busy:
            return
        self.cfg.read_async()

    def _cfg_on_save(self, reboot: bool) -> None:
        if not self._cfg_locked or self._cfg_busy:
            self._cfg_set_msg(self.tr_.tr("cfg_locked_need"), True)
            self._update_cfg_ui()
            return
        ssid = self.cfgSsidEdit.text()
        pw = self.cfgPassEdit.text()
        uid_text = self.cfgUidEdit.text().strip()
        host = self.cfgHostEdit.text().strip()
        if not 1 <= len(ssid.encode("utf-8")) <= 32:
            self._cfg_set_msg(self.tr_.tr("cfg_err_ssid"), True)
            self._update_cfg_ui()
            return
        try:
            normalize_uid_text(uid_text)
        except ValueError:
            self._cfg_set_msg(self.tr_.tr("cfg_err_uid"), True)
            self._update_cfg_ui()
            return
        try:
            validate_host(host)
        except ValueError:
            self._cfg_set_msg(self.tr_.tr("cfg_err_host"), True)
            self._update_cfg_ui()
            return
        net = None
        if self._cfg_net_supported:
            mode = "static" if self.cfgNetCombo.currentIndex() == 1 else "dhcp"
            try:
                net = validate_net(mode, self.cfgIpEdit.text(), self.cfgMaskEdit.text(),
                                   self.cfgGwEdit.text(), self.cfgDnsEdit.text())
            except ValueError as exc:
                key = "cfg_err_%s" % str(exc)
                if key not in ("cfg_err_ip", "cfg_err_mask", "cfg_err_gw", "cfg_err_dns"):
                    key = "cfg_err_net"
                self._cfg_set_msg(self.tr_.tr(key), True)
                self._update_cfg_ui()
                return
        self._cfg_msg = ""
        self._cfg_msg_error = False
        self.cfg.save_async(ssid, pw, uid_text, host, reboot, net)

    # ---- serial client signal handlers (main thread) ----
    def _on_cfg_log(self, level: str, text: str) -> None:
        self._cfg_log(level, text)

    def _on_cfg_busy(self, busy: bool) -> None:
        self._cfg_busy = busy
        self._update_cfg_ui()
        if not busy and self._cfg_autoread and self._cfg_locked:
            self._cfg_autoread = False
            self.cfg.read_async()

    def _on_cfg_identified(self, info: dict) -> None:
        self._cfg_locked = True
        self._cfg_info = info
        self._cfg_msg = ""
        self._cfg_msg_error = False
        self._cfg_autoread = True
        self._cfg_log("OK", self.tr_.tr("cfg_identified", tag=info.get("tag", "HIDEMU/1"),
                                        fw=info.get("fw", "?"), uid=info.get("uid_text", "?"),
                                        host=info.get("host", "")))
        self._update_cfg_ui()

    def _on_cfg_identify_failed(self, msg: str) -> None:
        self._cfg_log("WARN", "Identify failed: %s" % msg)
        self._cfg_unlock()
        self._cfg_set_msg(self.tr_.tr("cfg_not_found"), True)
        self._update_cfg_ui()

    def _on_cfg_read(self, cfg: dict) -> None:
        if not self._cfg_locked:
            return
        self._cfg_fill_fields(cfg)
        self._cfg_log("OK", self.tr_.tr("cfg_read_done"))
        self._update_cfg_ui()

    def _on_cfg_saved(self, cfg: dict, rebooted: bool) -> None:
        if cfg:
            self._cfg_fill_fields(cfg)
        self._cfg_log("OK", self.tr_.tr("cfg_saved_reboot" if rebooted else "cfg_saved"))
        if rebooted:
            self._cfg_unlock()
            self._cfg_set_msg(self.tr_.tr("cfg_saved_reboot"), False)
        self._update_cfg_ui()

    def _on_cfg_failed(self, msg: str) -> None:
        self._cfg_set_msg(msg, True)
        self._update_cfg_ui()

    def _update_cfg_ui(self) -> None:
        if self.configPage is None:
            return
        t = self.tr_
        locked = self._cfg_locked
        busy = self._cfg_busy
        idle = not locked
        self.cfgPortCombo.setEnabled(idle and not busy)
        self.cfgRefreshBtn.setEnabled(idle and not busy)
        self.cfgIdentifyBtn.setEnabled(idle and not busy)
        self.cfgUnlockBtn.setVisible(locked or busy)
        self.cfgUnlockBtn.setEnabled(not busy)
        form_on = locked and not busy
        for w in (self.cfgUidEdit, self.cfgRandomBtn, self.cfgHostEdit, self.cfgSsidEdit,
                  self.cfgPassEdit, self.cfgReadBtn, self.cfgSaveBtn, self.cfgSaveRebootBtn):
            w.setEnabled(form_on)
        net_on = form_on and self._cfg_net_supported
        self.cfgNetCombo.setEnabled(net_on)
        static_on = net_on and self.cfgNetCombo.currentIndex() == 1
        for w in (self.cfgIpEdit, self.cfgMaskEdit, self.cfgGwEdit, self.cfgDnsEdit):
            w.setEnabled(static_on)
        if locked:
            info = self._cfg_info
            self.cfgStatusLbl.setText(t.tr("cfg_status_locked", tag=info.get("tag", "HIDEMU/1"),
                                           fw=info.get("fw", "?"), baud=info.get("baud", 0)))
            self.cfgStatusLbl.setStyleSheet(f"color:{theme.OK}; font-size:11px;")
            self.cfgStatusDot.set_color(theme.OK)
        elif busy:
            self.cfgStatusLbl.setText(t.tr("cfg_status_busy"))
            self.cfgStatusLbl.setStyleSheet(f"color:{theme.WARN}; font-size:11px;")
            self.cfgStatusDot.set_color(theme.WARN)
        elif self._cfg_msg:
            self.cfgStatusLbl.setText(self._cfg_msg)
            self.cfgStatusLbl.setStyleSheet(
                f"color:{theme.ERR if self._cfg_msg_error else theme.MUTED}; font-size:11px;")
            self.cfgStatusDot.set_color(theme.ERR if self._cfg_msg_error else theme.DIM)
        else:
            self.cfgStatusLbl.setText(t.tr("cfg_status_idle"))
            self.cfgStatusLbl.setStyleSheet(f"color:{theme.MUTED}; font-size:11px;")
            self.cfgStatusDot.set_color(theme.DIM)
        self.cfgHintLbl.setText(t.tr("cfg_hint_apply") if locked else t.tr("cfg_hint_lock"))

    # ------------------------------------------------------------------ close
    def closeEvent(self, event) -> None:
        try:
            self._stop_capture()
            if self.net.controlled:
                self.net.release()
                time.sleep(0.05)
            self.cfg.close()
            self.net.shutdown()
        except Exception:
            pass
        self.settings.setValue("geometry", self.saveGeometry())
        super().closeEvent(event)
