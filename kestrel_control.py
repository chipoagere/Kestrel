#!/usr/bin/env python3
"""Kestrel Control entry point (also what PyInstaller packages for Windows).

    python kestrel_control.py            # watch the drone on tcp:127.0.0.1:5763
    python kestrel_control.py --demo     # simulated, clearly labelled
"""
import sys

from control.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
