"""Generate the HID Emulator brand icon for desktop (ICO/PNG) and Android.

Run from the repo root:  python tools/make_icons.py
Requires PySide6 (QtSvg) and Pillow.  All icons are pure vector shapes
(no fonts), rendered from SVG so every size stays crisp.
"""
from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESKTOP_ASSETS = os.path.join(ROOT, "desktop", "hidemu", "assets")
ANDROID_RES = os.path.join(ROOT, "android", "app", "src", "main", "res")
BRAND_DIR = os.path.join(ROOT, "assets", "brand")
os.makedirs(BRAND_DIR, exist_ok=True)
os.makedirs(DESKTOP_ASSETS, exist_ok=True)

from PySide6.QtCore import QByteArray, Qt  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PIL import Image  # noqa: E402


# --------------------------------------------------------------- vector art
def glyph_svg() -> str:
    """Glyph drawn in a 512x512 coordinate space (wireless arcs + keyboard)."""
    arcs = []
    for r, op in ((46, 1.0), (88, 0.8), (130, 0.55)):
        dx = r * 0.7071
        x1, y1 = 256 - dx, 190 - dx
        x2, y2 = 256 + dx, 190 - dx
        arcs.append(
            '<path d="M %.1f %.1f A %d %d 0 0 1 %.1f %.1f" fill="none" '
            'stroke="#4C8DFF" stroke-opacity="%.2f" stroke-width="20" '
            'stroke-linecap="round"/>' % (x1, y1, r, r, x2, y2, op))
    keys = []
    xs = [112, 173, 234, 295, 356]
    for y in (244, 292):
        for x in xs:
            keys.append('<rect x="%d" y="%d" width="44" height="34" rx="9" fill="#E7ECF3"/>' % (x, y))
    # bottom row: small key, accent space bar, small key
    keys.append('<rect x="112" y="340" width="44" height="40" rx="10" fill="#E7ECF3"/>')
    keys.append('<rect x="173" y="340" width="166" height="40" rx="12" fill="#4C8DFF"/>')
    keys.append('<rect x="356" y="340" width="44" height="40" rx="10" fill="#E7ECF3"/>')
    return (
        ''.join(arcs)
        + '<rect x="82" y="214" width="348" height="196" rx="46" fill="#172131" '
          'stroke="#2E4668" stroke-width="8"/>'
        + ''.join(keys)
    )


BG_DEFS = '''
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#182335"/>
      <stop offset="1" stop-color="#0B0E14"/>
    </linearGradient>
  </defs>'''


def svg_square() -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">'
        + BG_DEFS
        + '<rect x="12" y="12" width="488" height="488" rx="112" fill="url(#bg)"/>'
          '<rect x="12" y="12" width="488" height="488" rx="112" fill="none" '
          'stroke="#263854" stroke-width="8"/>'
        + glyph_svg()
        + '</svg>'
    )


def svg_round() -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">'
        + BG_DEFS
        + '<circle cx="256" cy="256" r="244" fill="url(#bg)"/>'
          '<circle cx="256" cy="256" r="244" fill="none" stroke="#263854" stroke-width="8"/>'
        + glyph_svg()
        + '</svg>'
    )


def svg_foreground() -> str:
    # adaptive icon foreground: 108x108 canvas, glyph inside the 66dp safe zone
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="108" height="108" viewBox="0 0 108 108">'
        '<g transform="translate(54 54) scale(0.188) translate(-256 -235)">'
        + glyph_svg()
        + '</g></svg>'
    )


def render_svg(svg: str, size: int) -> Image.Image:
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    renderer.render(painter)
    painter.end()
    ptr = img.constBits()
    # QImage.Format_ARGB32 is BGRA in memory on little-endian
    pil = Image.frombuffer("RGBA", (size, size), bytes(ptr), "raw", "BGRA", 0, 1)
    return pil.copy()


def save_png(img: Image.Image, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path, "PNG")


def main() -> int:
    sq_svg, rd_svg, fg_svg = svg_square(), svg_round(), svg_foreground()
    for name, svg in (("hidemu_icon.svg", sq_svg), ("hidemu_icon_round.svg", rd_svg),
                      ("hidemu_icon_foreground.svg", fg_svg)):
        with open(os.path.join(BRAND_DIR, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(svg)

    # master renders (supersampled then downscaled for crisp edges)
    sq_1024 = render_svg(sq_svg, 1024)
    rd_1024 = render_svg(rd_svg, 1024)
    fg_1024 = render_svg(fg_svg, 1024)

    # ---- desktop ----
    sq_256 = sq_1024.resize((256, 256), Image.LANCZOS)
    save_png(sq_256, os.path.join(DESKTOP_ASSETS, "hidemu.png"))
    save_png(sq_256, os.path.join(BRAND_DIR, "hidemu_256.png"))
    rd_1024.resize((256, 256), Image.LANCZOS).save(os.path.join(BRAND_DIR, "hidemu_round_256.png"))
    # multi-size ICO
    ico_sizes = [(256, 256), (128, 128), (64, 64), (56, 56), (48, 48), (40, 40),
                 (32, 32), (24, 24), (20, 20), (16, 16)]
    ico_path = os.path.join(DESKTOP_ASSETS, "hidemu.ico")
    sq_256.save(ico_path, format="ICO", sizes=ico_sizes)
    with open(os.path.join(DESKTOP_ASSETS, "hidemu_icon.svg"), "w", encoding="utf-8", newline="\n") as f:
        f.write(sq_svg)
    print("desktop icon ->", ico_path)

    # ---- Android legacy mipmaps (square + round) ----
    legacy = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
    for dpi, sz in legacy.items():
        d = os.path.join(ANDROID_RES, "mipmap-" + dpi)
        # remove old template webp icons
        for old in ("ic_launcher.webp", "ic_launcher_round.webp"):
            p = os.path.join(d, old)
            if os.path.exists(p):
                os.remove(p)
        save_png(sq_1024.resize((sz, sz), Image.LANCZOS), os.path.join(d, "ic_launcher.png"))
        save_png(rd_1024.resize((sz, sz), Image.LANCZOS), os.path.join(d, "ic_launcher_round.png"))

    # ---- Android adaptive foreground bitmaps (108dp at each density) ----
    fg_sizes = {"mdpi": 108, "hdpi": 162, "xhdpi": 216, "xxhdpi": 324, "xxxhdpi": 432}
    for dpi, sz in fg_sizes.items():
        d = os.path.join(ANDROID_RES, "mipmap-" + dpi)
        save_png(fg_1024.resize((sz, sz), Image.LANCZOS),
                 os.path.join(d, "ic_launcher_foreground.png"))

    # ---- adaptive icon xml + solid dark background ----
    anydpi = os.path.join(ANDROID_RES, "mipmap-anydpi-v26")
    for fn in ("ic_launcher.xml", "ic_launcher_round.xml"):
        with open(os.path.join(anydpi, fn), "w", encoding="utf-8", newline="\n") as f:
            f.write('''<?xml version="1.0" encoding="utf-8"?>
<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">
    <background android:drawable="@drawable/ic_launcher_background" />
    <foreground android:drawable="@mipmap/ic_launcher_foreground" />
    <monochrome android:drawable="@mipmap/ic_launcher_foreground" />
</adaptive-icon>
''')
    with open(os.path.join(ANDROID_RES, "drawable", "ic_launcher_background.xml"), "w",
              encoding="utf-8", newline="\n") as f:
        f.write('''<?xml version="1.0" encoding="utf-8"?>
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    android:width="108dp"
    android:height="108dp"
    android:viewportWidth="108"
    android:viewportHeight="108">
    <path
        android:fillColor="#0E1116"
        android:pathData="M0,0h108v108h-108z" />
</vector>
''')
    print("android icons updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
