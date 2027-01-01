"""HID Emulator Windows setup (PySide6).

Packaged as a single self-contained exe with the desktop build embedded under
``HIDEmulator/``.  Installing copies the app to a user selectable directory,
optionally creates Desktop and Start Menu shortcuts, and can launch the app.

Silent mode (used by tests / unattended installs):
    HIDEmulatorSetup.exe --silent --dir "D:\\Apps\\HIDEmulator" \
        [--no-desktop] [--no-startmenu] [--no-launch]
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import time
from typing import Optional

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

APP_NAME = "HID Emulator"
APP_VERSION = "1.3"
EXE_NAME = "HIDEmulator.exe"

BG = "#0E1116"
PANEL = "#161B24"
PANEL_HI = "#1D2533"
BORDER = "#243044"
BORDER_HI = "#33435E"
INPUT = "#10151D"
TEXT = "#E7ECF3"
MUTED = "#8B95A7"
DIM = "#5D6778"
ACCENT = "#4C8DFF"
ACCENT_HI = "#7AAEFF"
OK = "#3DD68C"
ERR = "#FF6470"


def _meipass(*parts: str) -> str:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, *parts)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)


def payload_dir() -> str:
    env = os.environ.get("HIDEMU_INSTALLER_PAYLOAD")
    if env and os.path.isdir(env):
        return env
    p = _meipass("HIDEmulator")
    if os.path.isdir(p):
        return p
    # source-run fallback: release/HIDEmulator next to the repo
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "release", "HIDEmulator")


def asset_path(name: str) -> str:
    p = _meipass("assets", name)
    if os.path.exists(p):
        return p
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", name)


def default_install_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, "Programs", "HIDEmulator")


def _shell_folder(csidl: int, fallback: str) -> str:
    try:
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(0, csidl, 0, 0, buf) == 0 and buf.value:
            return buf.value
    except Exception:
        pass
    return fallback


def desktop_dir() -> str:
    return os.environ.get("HIDEMU_INSTALLER_DESKTOP") or _shell_folder(
        0x0010, os.path.join(os.path.expanduser("~"), "Desktop"))


def programs_dir() -> str:
    return os.environ.get("HIDEMU_INSTALLER_PROGRAMS") or _shell_folder(
        0x0002, os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")),
                             "Microsoft", "Windows", "Start Menu", "Programs"))


def create_shortcut(lnk_path: str, target: str, workdir: str, icon: str) -> None:
    os.makedirs(os.path.dirname(lnk_path), exist_ok=True)
    env = dict(os.environ)
    env["HID_LNK"] = lnk_path
    env["HID_TARGET"] = target
    env["HID_WD"] = workdir
    env["HID_ICON"] = icon
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$s = $ws.CreateShortcut($env:HID_LNK); "
        "$s.TargetPath = $env:HID_TARGET; "
        "$s.WorkingDirectory = $env:HID_WD; "
        "$s.IconLocation = $env:HID_ICON; "
        "$s.Description = 'HID Emulator'; "
        "$s.Save()"
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    res = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        env=env, capture_output=True, text=True, timeout=30, creationflags=flags)
    if res.returncode != 0 or not os.path.exists(lnk_path):
        raise RuntimeError("shortcut failed: %s" % (res.stderr or res.stdout or "unknown error").strip())


def normalize_dir(text: str) -> Optional[str]:
    t = os.path.expandvars((text or "").strip().strip('"'))
    if not t:
        return None
    if not os.path.isabs(t):
        return None
    p = os.path.normpath(t)
    drive, tail = os.path.splitdrive(p)
    if tail in ("\\", "/") or not tail:
        return None
    return p


def do_install(target_dir: str, desktop_shortcut: bool, startmenu_shortcut: bool,
               progress=None) -> str:
    """Copy payload and create shortcuts.  Returns installed exe path."""
    src = payload_dir()
    if not os.path.isdir(src):
        raise RuntimeError("embedded payload not found")
    src_abs = os.path.abspath(src).lower()
    dst_abs = os.path.abspath(target_dir).lower()
    if dst_abs == src_abs or dst_abs.startswith(src_abs + os.sep):
        raise RuntimeError("invalid install directory")
    os.makedirs(target_dir, exist_ok=True)

    files = []
    total = 0
    for root, _dirs, names in os.walk(src):
        for n in names:
            full = os.path.join(root, n)
            rel = os.path.relpath(full, src)
            try:
                size = os.path.getsize(full)
            except OSError:
                size = 0
            files.append((full, rel, size))
            total += size
    done = 0
    last_emit = 0.0
    for full, rel, size in files:
        out_path = os.path.join(target_dir, rel)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        shutil.copy2(full, out_path)
        done += size
        if progress is not None:
            now = time.monotonic()
            if now - last_emit > 0.03:
                last_emit = now
                progress(5 + int(85 * done / max(1, total)), "Copying %s" % rel)

    exe_path = os.path.join(target_dir, EXE_NAME)
    if not os.path.exists(exe_path):
        raise RuntimeError("installed executable missing")
    icon_spec = exe_path + ",0"
    if desktop_shortcut:
        create_shortcut(os.path.join(desktop_dir(), "HID Emulator.lnk"), exe_path, target_dir, icon_spec)
    if progress is not None:
        progress(94, "Shortcuts")
    if startmenu_shortcut:
        lnk = os.path.join(programs_dir(), "HID Emulator", "HID Emulator.lnk")
        create_shortcut(lnk, exe_path, target_dir, icon_spec)
    if progress is not None:
        progress(100, "Installed")
    return exe_path


class InstallThread(QThread):
    progress = Signal(int, str)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, target: str, desktop_sc: bool, menu_sc: bool, parent=None):
        super().__init__(parent)
        self.target = target
        self.desktop_sc = desktop_sc
        self.menu_sc = menu_sc

    def run(self) -> None:
        try:
            exe = do_install(self.target, self.desktop_sc, self.menu_sc,
                             lambda p, t: self.progress.emit(p, t))
            self.done.emit(exe)
        except Exception as exc:
            self.failed.emit(str(exc))


QSS = """
QWidget {
    background: %(bg)s;
    color: %(text)s;
    font-family: "Segoe UI", "Microsoft YaHei UI", sans-serif;
    font-size: 13px;
}
QLabel#appTitle { font-size: 20px; font-weight: 700; letter-spacing: 2px; }
QLabel#appSub { color: %(muted)s; font-size: 11px; letter-spacing: 1px; }
QLabel#caption { color: %(muted)s; font-size: 10px; font-weight: 700; letter-spacing: 1.5px; }
QLabel#hint { color: %(dim)s; font-size: 11px; }
QLabel#status { color: %(muted)s; font-size: 11px; }
QFrame#card { background: %(panel)s; border: 1px solid %(border)s; border-radius: 10px; }
QLineEdit {
    background: %(input)s; border: 1px solid %(border)s; border-radius: 7px;
    padding: 6px 10px; color: %(text)s; min-height: 22px;
}
QLineEdit:focus { border-color: %(accent)s; }
QLineEdit:disabled { color: %(dim)s; }
QPushButton {
    background: %(panel_hi)s; color: %(text)s; border: 1px solid %(border)s;
    border-radius: 7px; padding: 8px 16px; font-weight: 600;
}
QPushButton:hover { border-color: %(border_hi)s; background: #222C3C; }
QPushButton:disabled { color: %(dim)s; background: %(panel)s; }
QPushButton#primary { background: %(accent)s; color: #08111F; border-color: %(accent)s; }
QPushButton#primary:hover { background: %(accent_hi)s; border-color: %(accent_hi)s; }
QPushButton#primary:disabled { background: #22314E; color: #5F7196; border-color: #22314E; }
QPushButton#ghost { background: transparent; border-color: transparent; color: %(muted)s; }
QPushButton#ghost:hover { color: %(text)s; }
QCheckBox { spacing: 8px; color: %(text)s; }
QCheckBox::indicator {
    width: 16px; height: 16px; border-radius: 4px;
    border: 1px solid %(border_hi)s; background: %(input)s;
}
QCheckBox::indicator:checked { background: %(accent)s; border-color: %(accent)s; image: url(__CHECK__); }
QProgressBar {
    background: %(input)s; border: 1px solid %(border)s; border-radius: 4px;
    height: 8px; text-align: center; color: transparent;
}
QProgressBar::chunk { background: %(accent)s; border-radius: 3px; }
""" % dict(bg=BG, panel=PANEL, panel_hi=PANEL_HI, border=BORDER, border_hi=BORDER_HI,
           input=INPUT, text=TEXT, muted=MUTED, dim=DIM, accent=ACCENT, accent_hi=ACCENT_HI)


class InstallerWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("HID Emulator Setup")
        self.setFixedSize(570, 452)
        self.setWindowIcon(QIcon(asset_path("icon.ico")))
        self.worker: Optional[InstallThread] = None
        self.installed_exe = ""
        self.installing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        # header
        head = QHBoxLayout()
        head.setSpacing(14)
        logo = QLabel()
        logo.setFixedSize(60, 60)
        logo.setPixmap(QIcon(asset_path("icon.png")).pixmap(60, 60))
        logo.setStyleSheet("background: transparent;")
        htext = QVBoxLayout()
        htext.setSpacing(2)
        title = QLabel(APP_NAME.upper())
        title.setObjectName("appTitle")
        sub = QLabel("WINDOWS SETUP  /  VERSION %s" % APP_VERSION)
        sub.setObjectName("appSub")
        htext.addStretch(1)
        htext.addWidget(title)
        htext.addWidget(sub)
        htext.addStretch(1)
        head.addWidget(logo)
        head.addLayout(htext, 1)
        root.addLayout(head)

        # install location card
        card = QFrame()
        card.setObjectName("card")
        cv = QVBoxLayout(card)
        cv.setContentsMargins(14, 12, 14, 14)
        cv.setSpacing(8)
        cap = QLabel("INSTALL LOCATION")
        cap.setObjectName("caption")
        cv.addWidget(cap)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.pathEdit = QLineEdit(default_install_dir())
        self.pathEdit.setMinimumHeight(34)
        self.browseBtn = QPushButton("Browse...")
        self.browseBtn.setCursor(Qt.PointingHandCursor)
        self.browseBtn.clicked.connect(self._browse)
        row.addWidget(self.pathEdit, 1)
        row.addWidget(self.browseBtn)
        cv.addLayout(row)
        hint = QLabel("Installed for the current user. No administrator rights are required by the default path.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        cv.addWidget(hint)
        root.addWidget(card)

        # options card
        card2 = QFrame()
        card2.setObjectName("card")
        c2 = QVBoxLayout(card2)
        c2.setContentsMargins(14, 12, 14, 12)
        c2.setSpacing(9)
        cap2 = QLabel("OPTIONS")
        cap2.setObjectName("caption")
        c2.addWidget(cap2)
        self.cbDesktop = QCheckBox("Create a Desktop shortcut")
        self.cbDesktop.setChecked(True)
        self.cbStart = QCheckBox("Create a Start Menu shortcut")
        self.cbStart.setChecked(True)
        self.cbLaunch = QCheckBox("Launch HID Emulator after installation")
        self.cbLaunch.setChecked(True)
        c2.addWidget(self.cbDesktop)
        c2.addWidget(self.cbStart)
        c2.addWidget(self.cbLaunch)
        root.addWidget(card2)

        # progress + status
        prog_box = QVBoxLayout()
        prog_box.setSpacing(6)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.status = QLabel("Ready to install.")
        self.status.setObjectName("status")
        prog_box.addWidget(self.progress)
        prog_box.addWidget(self.status)
        root.addLayout(prog_box)
        root.addStretch(1)

        # buttons
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns.addStretch(1)
        self.cancelBtn = QPushButton("Cancel")
        self.cancelBtn.setObjectName("ghost")
        self.cancelBtn.setCursor(Qt.PointingHandCursor)
        self.cancelBtn.clicked.connect(self.close)
        self.installBtn = QPushButton("Install")
        self.installBtn.setObjectName("primary")
        self.installBtn.setCursor(Qt.PointingHandCursor)
        self.installBtn.setMinimumWidth(120)
        self.installBtn.setDefault(True)
        self.installBtn.clicked.connect(self._on_primary)
        btns.addWidget(self.cancelBtn)
        btns.addWidget(self.installBtn)
        root.addLayout(btns)

    # ------------------------------------------------------------- actions
    def _browse(self) -> None:
        start = normalize_dir(self.pathEdit.text()) or default_install_dir()
        picked = QFileDialog.getExistingDirectory(self, "Select install folder", start)
        if picked:
            self.pathEdit.setText(os.path.normpath(picked))

    def _on_primary(self) -> None:
        if not self.installing and self.installed_exe:
            self.close()
            return
        if self.installing:
            return
        target = normalize_dir(self.pathEdit.text())
        if not target:
            self._set_status("Please choose a valid absolute install folder (not a drive root).", error=True)
            return
        try:
            os.makedirs(target, exist_ok=True)
        except OSError as exc:
            self._set_status("Cannot create folder: %s" % exc, error=True)
            return
        if not os.access(target, os.W_OK):
            self._set_status("Folder is not writable: %s" % target, error=True)
            return
        self.pathEdit.setText(target)
        self._set_busy(True)
        self.progress.setValue(0)
        self._set_status("Preparing...")
        self.worker = InstallThread(target, self.cbDesktop.isChecked(), self.cbStart.isChecked(), self)
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _on_progress(self, pct: int, text: str) -> None:
        self.progress.setValue(max(0, min(100, pct)))
        self._set_status(text)

    def _on_done(self, exe: str) -> None:
        self.installing = False
        self.installed_exe = exe
        self.progress.setValue(100)
        target = os.path.dirname(exe)
        self._set_status("Installed successfully to %s" % target, ok=True)
        self.installBtn.setText("Finish")
        self.installBtn.setEnabled(True)
        self.cancelBtn.setText("Open folder")
        try:
            self.cancelBtn.clicked.disconnect()
        except Exception:
            pass
        self.cancelBtn.clicked.connect(lambda: os.startfile(target))
        for w in (self.pathEdit, self.browseBtn, self.cbDesktop, self.cbStart):
            w.setEnabled(False)
        if self.cbLaunch.isChecked():
            self._launch(exe)

    def _launch(self, exe: str) -> None:
        try:
            subprocess.Popen([exe], cwd=os.path.dirname(exe), close_fds=True)
        except Exception as exc:
            self._set_status("Installed, but launch failed: %s" % exc, error=True)

    def _on_failed(self, msg: str) -> None:
        self.installing = False
        self._set_busy(False)
        self.progress.setValue(0)
        self._set_status("Installation failed: %s" % msg, error=True)

    def _set_busy(self, busy: bool) -> None:
        self.installing = busy
        self._set_status("")
        for w in (self.pathEdit, self.browseBtn, self.cbDesktop, self.cbStart, self.cbLaunch):
            w.setEnabled(not busy)
        self.installBtn.setEnabled(not busy)
        self.installBtn.setText("Installing..." if busy else "Install")
        self.cancelBtn.setEnabled(not busy)

    def _set_status(self, text: str, error: bool = False, ok: bool = False) -> None:
        self.status.setText(text)
        color = ERR if error else (OK if ok else MUTED)
        self.status.setStyleSheet("color: %s; font-size: 11px;" % color)


def stylesheet() -> str:
    return QSS.replace("__CHECK__", asset_path("check.png").replace("\\", "/"))


def run_silent(argv: list) -> int:
    target = None
    desktop = True
    startmenu = True
    launch = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--dir" and i + 1 < len(argv):
            target = argv[i + 1]
            i += 2
            continue
        if a == "--no-desktop":
            desktop = False
        elif a == "--no-startmenu":
            startmenu = False
        elif a == "--launch":
            launch = True
        i += 1
    if target is None:
        target = default_install_dir()
    norm = normalize_dir(target)
    if not norm:
        return 2
    try:
        exe = do_install(norm, desktop, startmenu)
        if launch:
            subprocess.Popen([exe], cwd=norm, close_fds=True)
        return 0
    except Exception as exc:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                                   "hidemu_setup_error.log"), "w", encoding="utf-8") as f:
                f.write(str(exc))
        except Exception:
            pass
        return 3


def main() -> int:
    argv = sys.argv[1:]
    if "--silent" in argv:
        return run_silent(argv)
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("HID Emulator Setup")
    app.setStyle("Fusion")
    app.setStyleSheet(stylesheet())
    app.setWindowIcon(QIcon(asset_path("icon.ico")))
    w = InstallerWindow()
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
