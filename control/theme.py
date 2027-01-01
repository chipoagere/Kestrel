"""Kestrel Control look, matched to the Kestrel pilot deck.

Near-black background, dark rounded cards with thin borders, white text,
grey secondary text, and red kept for alerts. Archivo for headings and text
(thin and light), IBM Plex Mono for small uppercase labels and numbers.
No gradients, no glow. Fonts are bundled, so every computer looks the same.

Fonts are set in code, not in the stylesheet: a stylesheet font rule would
override every per-widget font (and letter spacing) set below.
"""
from __future__ import annotations

import glob
import os

COLOURS = {
    "bg": "#0A0A0B",
    "panel": "#151517",
    "border": "#34343A",
    "text": "#F4F4F6",
    "muted": "#A8A8B0",
    "alert": "#FF5A4E",
    # Derived from the above (same hues, different strength), not new colours.
    "grid": "#202023",
    "faint": "#6E6E76",
}

LEVEL_COLOURS = {"LOW": COLOURS["muted"], "MEDIUM": COLOURS["text"], "HIGH": COLOURS["alert"],
                 "WATCH": COLOURS["muted"], "CHECK": COLOURS["text"], "ALERT": COLOURS["alert"]}
ZONE_STYLE = {   # (outline, fill, fill alpha 0-255, dashed)
    "work_area": (COLOURS["muted"], COLOURS["border"], 150, False),
    "restricted": (COLOURS["alert"], COLOURS["alert"], 40, False),
    "fence_buffer": (COLOURS["muted"], COLOURS["text"], 18, True),
}

SANS = "Archivo"
MONO = "IBM Plex Mono"
FONT_DIR = os.path.join(os.path.dirname(__file__), "assets", "fonts")


_REGISTERED: set[str] = set()
# Each bundled weight registers as its own family on most systems. Asking
# for that family by name guarantees the thin and light cuts are used
# (plain "Archivo" + a weight can fall back to Regular on Windows).
_WEIGHT_NAMES = {100: "Thin", 200: "ExtraLight", 300: "Light", 500: "Medium", 600: "SemiBold"}


def load_fonts() -> list[str]:
    """Register the bundled fonts with Qt. Returns the family names found."""
    from PySide6.QtGui import QFontDatabase
    for path in sorted(glob.glob(os.path.join(FONT_DIR, "*.ttf"))):
        fid = QFontDatabase.addApplicationFont(path)
        if fid >= 0:
            _REGISTERED.update(QFontDatabase.applicationFontFamilies(fid))
    return sorted(_REGISTERED)


def _family(base: str, weight: int) -> str:
    name = _WEIGHT_NAMES.get(weight)
    return f"{base} {name}" if name and f"{base} {name}" in _REGISTERED else base


def sans(size: float, weight: int = 400, spacing: float = 100.0):
    from PySide6.QtGui import QFont
    f = QFont(_family(SANS, weight))
    f.setPointSizeF(size)
    f.setWeight(QFont.Weight(weight))
    if spacing != 100.0:
        f.setLetterSpacing(QFont.PercentageSpacing, spacing)
    return f


def mono(size: float, weight: int = 400, spacing: float = 112.0):
    """Small labels and numbers. Wide spacing, as on the deck's gate cards."""
    from PySide6.QtGui import QFont
    f = QFont(_family(MONO, weight))
    f.setStyleHint(QFont.Monospace)
    f.setPointSizeF(size)
    f.setWeight(QFont.Weight(weight))
    f.setLetterSpacing(QFont.PercentageSpacing, spacing)
    return f


C = COLOURS
STYLESHEET = f"""
QWidget {{ background: {C['bg']}; color: {C['text']}; }}
QLabel {{ background: transparent; }}
QFrame#topbar {{ background: {C['bg']}; border-bottom: 1px solid {C['border']}; }}
QFrame#card {{ background: {C['panel']}; border: 1px solid {C['border']}; border-radius: 12px; }}
QFrame#card QLabel {{ background: transparent; }}
QFrame#simbanner {{ background: {C['text']}; }}
QLabel#simtext {{ color: {C['bg']}; }}
QLabel#muted, QLabel#cap {{ color: {C['muted']}; }}
QLabel#badge {{ color: {C['muted']}; border: 1px solid {C['border']}; border-radius: 10px;
               padding: 0px 10px; min-height: 20px; max-height: 20px; }}
QLabel#photo {{ background: {C['bg']}; border: 1px solid {C['border']}; border-radius: 8px;
               color: {C['muted']}; }}
QLineEdit {{ background: {C['panel']}; border: 1px solid {C['border']}; border-radius: 8px;
            padding: 6px 10px; color: {C['text']}; selection-background-color: {C['border']}; }}
QLineEdit:disabled {{ color: {C['muted']}; }}
QPushButton {{ background: {C['panel']}; color: {C['text']}; border: 1px solid {C['border']};
              border-radius: 8px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {C['muted']}; }}
QPushButton:disabled {{ color: {C['faint']}; border-color: {C['panel']}; }}
QPushButton#seg {{ border-radius: 13px; padding: 0px 16px; min-height: 26px; max-height: 26px; color: {C['muted']};
                  background: transparent; border: 1px solid {C['border']}; }}
QPushButton#seg:checked {{ background: {C['text']}; color: {C['bg']}; border-color: {C['text']}; }}
QPushButton#refresh {{ border-radius: 16px; padding: 0px 24px; min-height: 32px; max-height: 32px; color: {C['text']};
                      background: {C['panel']}; border: 2px solid {C['text']}; }}
QPushButton#refresh:hover {{ background: {C['border']}; }}
QPushButton#refresh:disabled {{ color: {C['muted']}; border-color: {C['muted']}; }}
QPushButton#real {{ color: {C['alert']}; border-color: {C['alert']}; }}
QPushButton#real:checked {{ background: {C['alert']}; color: {C['bg']}; }}
QPushButton#false {{ color: {C['text']}; border-color: {C['muted']}; }}
QPushButton#false:checked {{ background: {C['text']}; color: {C['bg']}; border-color: {C['text']}; }}
QPushButton#real:disabled, QPushButton#false:disabled {{ color: {C['faint']}; border-color: {C['border']}; }}
QListWidget {{ background: transparent; border: none; outline: 0; }}
QListWidget::item {{ padding: 9px 4px; border-bottom: 1px solid {C['border']}; }}
QListWidget::item:selected {{ background: {C['bg']}; color: {C['text']}; border-radius: 6px; }}
QStatusBar {{ background: {C['bg']}; color: {C['muted']}; border-top: 1px solid {C['border']}; }}
QStatusBar::item {{ border: none; }}
QSplitter::handle {{ background: {C['bg']}; }}
QScrollBar:vertical {{ background: transparent; width: 6px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {C['border']}; border-radius: 3px; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QDateTimeEdit, QComboBox {{ background: {C['panel']}; border: 1px solid {C['border']}; border-radius: 8px;
            padding: 4px 10px; color: {C['text']}; min-height: 22px; }}
QDateTimeEdit:hover, QComboBox:hover {{ border-color: {C['muted']}; }}
QComboBox::drop-down, QDateTimeEdit::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{ background: {C['panel']}; border: 1px solid {C['border']};
            selection-background-color: {C['bg']}; color: {C['text']}; }}
QSlider {{ background: transparent; min-height: 22px; }}
QSlider::groove:horizontal {{ height: 2px; background: {C['border']}; }}
QSlider::sub-page:horizontal {{ background: {C['muted']}; }}
QSlider::handle:horizontal {{ background: {C['text']}; width: 12px; height: 12px; margin: -5px 0; border-radius: 6px; }}
QSlider::handle:horizontal:disabled {{ background: {C['border']}; }}
QCalendarWidget QWidget {{ background: {C['panel']}; color: {C['text']}; }}
QScrollBar:horizontal {{ height: 0; }}
QToolTip {{ background: {C['panel']}; color: {C['text']}; border: 1px solid {C['border']}; }}
"""
