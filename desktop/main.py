"""HID Emulator desktop control console (PySide6)."""
import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from hidemu import theme
from hidemu.window import MainWindow


def asset_path(name: str) -> str:
    """Resolve a bundled asset both in source runs and inside a PyInstaller bundle."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        candidate = os.path.join(base, "hidemu", "assets", name)
        if os.path.exists(candidate):
            return candidate
        return os.path.join(base, "assets", name)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "hidemu", "assets", name)


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("HID Emulator")
    app.setOrganizationName("HIDEmulator")
    app.setWindowIcon(QIcon(asset_path("hidemu.ico")))
    app.setStyle("Fusion")
    app.setStyleSheet(theme.QSS)
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
