"""Kestrel Control colours and stylesheet: dark command-centre look.

Deep blue-black panels, one cyan accent for the site and drone, and the
alert colours reserved for alerts so they always stand out.
"""

COLOURS = {
    "bg": "#0a0e14",
    "panel": "#111720",
    "panel2": "#161e2a",
    "border": "#223044",
    "text": "#d8e1ec",
    "muted": "#6f8299",
    "accent": "#38c6e8",
    "map_bg": "#070b10",
    "grid": "#142030",
    "perimeter": "#38c6e8",
    "trail": "#2a8fb0",
    "drone": "#f2f6fa",
    "ok": "#3fcf7f",
    "warn": "#f0a43a",
    "bad": "#ef4c4c",
    "sim": "#f0a43a",
}

LEVEL_COLOURS = {"LOW": "#3fcf7f", "MEDIUM": "#f0a43a", "HIGH": "#ef4c4c"}
ZONE_COLOURS = {"work_area": "#3fcf7f", "restricted": "#ef4c4c", "fence_buffer": "#f0a43a"}

C = COLOURS
STYLESHEET = f"""
QWidget {{ background: {C['bg']}; color: {C['text']};
          font-family: "DejaVu Sans", "Segoe UI", sans-serif; font-size: 10pt; }}
QFrame#topbar {{ background: {C['panel']}; border-bottom: 1px solid {C['border']}; }}
QFrame#side {{ background: {C['panel']}; border-left: 1px solid {C['border']}; }}
QFrame#simbanner {{ background: {C['sim']}; }}
QLabel#simtext {{ background: transparent; color: #1a1205; font-weight: bold; letter-spacing: 2px; }}
QLabel#brand {{ color: {C['text']}; font-weight: bold; font-size: 12pt; letter-spacing: 3px;
               background: transparent; }}
QLabel#cap {{ color: {C['muted']}; font-size: 8pt; letter-spacing: 1px; background: transparent; }}
QLabel#val {{ font-family: "DejaVu Sans Mono", "Consolas", monospace; font-size: 13pt;
             font-weight: bold; background: transparent; }}
QLabel#badge {{ color: {C['accent']}; border: 1px solid {C['accent']}; border-radius: 3px;
               padding: 2px 6px; font-size: 8pt; font-weight: bold; letter-spacing: 1px;
               background: transparent; }}
QLabel#section {{ color: {C['muted']}; font-size: 8pt; font-weight: bold; letter-spacing: 2px;
                 background: transparent; }}
QLabel#photo {{ background: {C['map_bg']}; border: 1px solid {C['border']}; color: {C['muted']}; }}
QLineEdit {{ background: {C['bg']}; border: 1px solid {C['border']}; border-radius: 3px;
            padding: 4px 6px; font-family: "DejaVu Sans Mono", monospace; }}
QLineEdit:disabled {{ color: {C['muted']}; }}
QPushButton {{ background: {C['panel2']}; border: 1px solid {C['border']}; border-radius: 3px;
              padding: 6px 12px; }}
QPushButton:hover {{ border-color: {C['accent']}; }}
QPushButton:disabled {{ color: {C['muted']}; border-color: {C['panel2']}; }}
QPushButton#real {{ border-color: {C['bad']}; color: {C['bad']}; font-weight: bold; }}
QPushButton#real:checked {{ background: {C['bad']}; color: {C['bg']}; }}
QPushButton#false {{ border-color: {C['ok']}; color: {C['ok']}; font-weight: bold; }}
QPushButton#false:checked {{ background: {C['ok']}; color: {C['bg']}; }}
QListWidget {{ background: {C['bg']}; border: 1px solid {C['border']}; outline: 0; }}
QListWidget::item {{ padding: 6px; border-bottom: 1px solid {C['panel2']}; }}
QListWidget::item:selected {{ background: {C['panel2']}; color: {C['text']};
                              border-left: 3px solid {C['accent']}; }}
QTextEdit, QPlainTextEdit {{ background: {C['bg']}; border: 1px solid {C['border']}; }}
QStatusBar {{ background: {C['panel']}; color: {C['muted']}; border-top: 1px solid {C['border']}; }}
QSplitter::handle {{ background: {C['border']}; }}
QScrollBar:vertical {{ background: {C['bg']}; width: 8px; }}
QScrollBar::handle:vertical {{ background: {C['border']}; border-radius: 4px; }}
"""
