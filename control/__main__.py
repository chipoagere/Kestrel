"""Start Kestrel Control:  python -m control  [--demo] [--address tcp:127.0.0.1:5763]"""
from __future__ import annotations

import argparse
import os
import sys

from kestrel_core.config import REPO_DIR

from .link import DEFAULT_ADDRESS

# A PyInstaller .exe unpacks itself to a temp folder, so look for
# config.yaml, intrusions.log and snapshots/ next to the .exe instead.
BASE_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else REPO_DIR


def _latlon(text: str):
    from .site import parse_latlon
    try:
        return parse_latlon(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="kestrel-control",
                                description="Kestrel Control: watch-only drone monitor.")
    p.add_argument("--demo", action="store_true",
                   help="simulated drone and alerts, clearly labelled; no real data is touched")
    p.add_argument("--address", default=DEFAULT_ADDRESS,
                   help=f"MAVLink address to listen on (default {DEFAULT_ADDRESS})")
    p.add_argument("--config", default=os.path.join(BASE_DIR, "config.yaml"),
                   help="site config with the perimeter and zones")
    p.add_argument("--log", default=os.path.join(BASE_DIR, "intrusions.log"))
    p.add_argument("--snapshots", default=os.path.join(BASE_DIR, "snapshots"))
    p.add_argument("--reviews", default=os.path.join(BASE_DIR, "reviews.jsonl"),
                   help="where your Real threat / False alarm answers are saved")
    p.add_argument("--settings", default=os.path.join(BASE_DIR, "kestrel_control.yaml"),
                   help="this computer's display settings: site location, tile source")
    p.add_argument("--home", type=_latlon, default=None, metavar="LAT,LON",
                   help="the take-off point's location, e.g. --home=-17.8,31.05")
    p.add_argument("--cache", default=None, help="folder for cached satellite tiles")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    from PySide6.QtWidgets import QApplication

    from .qt_app import MainWindow
    from .theme import STYLESHEET, load_fonts, sans

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Kestrel Control")
    app.setOrganizationName("Quorin")
    app.setDesktopFileName("kestrel-control")  # matches the .desktop file, for the dock icon
    load_fonts()
    app.setFont(sans(10))
    app.setStyleSheet(STYLESHEET)
    win = MainWindow(demo=args.demo, address=args.address, config_path=args.config,
                     log_path=args.log, snapshot_dir=args.snapshots, reviews_path=args.reviews,
                     settings_path=args.settings, home=args.home, cache_dir=args.cache)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
