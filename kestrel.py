#!/usr/bin/env python3
"""
Kestrel - the single command that runs the whole system.

Phase 1: collects and saves the mission settings. The patrol, AI and
investigate behaviour are wired in from Phase 2 onwards; until then the old
patrol.py and detect.py still work on their own.
"""
import argparse
import sys

from kestrel_core import wizard


def main() -> int:
    parser = argparse.ArgumentParser(description="Kestrel autonomous security drone")
    parser.add_argument("--config", default="config.yaml", help="settings file (default: config.yaml)")
    args = parser.parse_args()

    try:
        wizard.setup(args.config)
    except (KeyboardInterrupt, EOFError):
        # Ctrl+C / Ctrl+D mid-question: leave the old file untouched.
        print("\nSetup cancelled; nothing was saved.")
        return 1

    print("\nSettings ready. (Flight is added in Phase 2.)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
