"""
The site Kestrel is flying right now, shared with Kestrel Control.

Kestrel can fly any config file, and that file can be edited after take-off,
so Control can't tell from config files which perimeter is in force. Kestrel
therefore writes the one it loaded to active_site.yaml, next to
intrusions.log, at the start of every run, and Control draws that.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass

import yaml

from .config import Config, ConfigError, from_dict, to_dict

FILENAME = "active_site.yaml"
# Only what Control shows. The rest (e.g. a camera address, which can hold a
# password) stays in the config file.
SHARED = ("perimeter", "fence", "fence_gap_m", "zones", "geofence_margin_m", "patrol_altitude_m", "battery_return_pct")


@dataclass
class ActiveSite:
    cfg: Config
    source: str       # the config file Kestrel loaded
    started: str      # local time that run started


def write(cfg: Config, source: str, path: str = FILENAME) -> None:
    full = to_dict(cfg)
    data = {"source": source, "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "site": {k: full[k] for k in SHARED if k in full}}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("# Written by Kestrel at the start of each run; Kestrel Control draws it.\n"
                "# Editing this does not change where the drone flies.\n")
        yaml.safe_dump(data, f, sort_keys=False, default_flow_style=None)
    os.replace(tmp, path)   # Control never sees a half-written file


def read(path: str) -> ActiveSite:
    """Raises OSError if it can't be read, ConfigError if it isn't usable."""
    with open(path, encoding="utf-8") as f:
        try:
            data = yaml.safe_load(f)
        except (yaml.YAMLError, UnicodeDecodeError) as e:
            raise ConfigError([f"not valid YAML: {e}"])
    if not isinstance(data, dict) or not isinstance(data.get("site"), dict) \
            or "perimeter" not in data["site"]:
        raise ConfigError(["no perimeter in it"])   # never fall back to the default one
    return ActiveSite(from_dict(data["site"]), str(data.get("source", "")), str(data.get("started", "")))
