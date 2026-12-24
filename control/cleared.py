"""
Alerts REFRESH has cleared from the LIVE screen, one key per line.

This only decides what the live list shows. The alert log, the photos and
the saved answers are never touched, and REPORTS still covers everything.
Keys are remembered, not a time, so a new alert can never be hidden by a
wrong clock.
"""
from __future__ import annotations

import os


class Cleared:
    def __init__(self, path: str | None):
        self.path = path            # None: remember for this run only
        self.keys: set[str] = set()
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    self.keys = {line.strip() for line in f if line.strip()}
            except (OSError, UnicodeDecodeError):
                pass                # unreadable: show every alert

    def __contains__(self, key: str) -> bool:
        return key in self.keys

    def add(self, keys) -> None:
        self._set(self.keys | set(keys))

    def remove(self, keys) -> None:
        self._set(self.keys - set(keys))

    def _set(self, keys: set[str]) -> None:
        self.keys = keys            # applies to this run even if saving fails
        if not self.path:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(k + "\n" for k in sorted(keys))
        os.replace(tmp, self.path)
