"""Start Kestrel Control:  python -m control  [--demo] [--address tcp:127.0.0.1:5770]"""
from __future__ import annotations

import argparse
import glob
import os
import sys

from kestrel_core.config import REPO_DIR

from .link import DEFAULT_ADDRESS

# A PyInstaller .exe unpacks itself to a temp folder, so its own files
# (settings) live next to the .exe instead.
FROZEN = getattr(sys, "frozen", False)
BASE_DIR = os.path.dirname(sys.executable) if FROZEN else REPO_DIR
WSL_ROOTS = ("\\\\wsl.localhost", "\\\\wsl$")
WSL_DISTROS = ("Ubuntu", "Ubuntu-24.04", "Ubuntu-22.04")


def find_kestrel_dir() -> str:
    """Where Kestrel writes its log and photos. From the repo that's the repo.
    The Windows .exe looks next to itself, then for Kestrel inside WSL, so
    alerts and photos show up without any setup."""
    if not FROZEN or os.path.exists(os.path.join(BASE_DIR, "intrusions.log")):
        return BASE_DIR
    for root in WSL_ROOTS:
        for distro in WSL_DISTROS:
            found = sorted(glob.glob(os.path.join(root, distro, "home", "*", "kestrel", "intrusions.log")))
            if found:
                return os.path.dirname(found[0])
    return BASE_DIR


def _latlon(text: str):
    from .site import parse_latlon
    try:
        return parse_latlon(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))


def parse_args(argv=None, kestrel_dir: str | None = None) -> argparse.Namespace:
    kdir = kestrel_dir or BASE_DIR
    local_config = os.path.join(BASE_DIR, "config.yaml")
    p = argparse.ArgumentParser(prog="kestrel-control",
                                description="Kestrel Control: watch-only drone monitor.")
    p.add_argument("--demo", action="store_true",
                   help="simulated drone and alerts, clearly labelled; no real data is touched")
    p.add_argument("--address", default=None,
                   help="MAVLink address to listen on (default: the one last typed "
                        f"into the app, or {DEFAULT_ADDRESS})")
    p.add_argument("--config", default=local_config if os.path.exists(local_config)
                   else os.path.join(kdir, "config.yaml"),
                   help="site config with the perimeter and zones")
    p.add_argument("--log", default=os.path.join(kdir, "intrusions.log"))
    p.add_argument("--snapshots", default=os.path.join(kdir, "snapshots"))
    p.add_argument("--reviews", default=os.path.join(kdir, "reviews.jsonl"),
                   help="where your Real threat / False alarm answers are saved")
    p.add_argument("--settings", default=os.path.join(BASE_DIR, "kestrel_control.yaml"),
                   help="this computer's display settings: site location, tile source")
    p.add_argument("--home", type=_latlon, default=None, metavar="LAT,LON",
                   help="the take-off point's location, e.g. --home=-17.8,31.05")
    p.add_argument("--cache", default=None, help="folder for cached satellite tiles")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv, find_kestrel_dir())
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
