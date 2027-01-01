"""
Kestrel Control's own settings, kept in kestrel_control.yaml on this computer.

Separate from config.yaml on purpose: that file is the drone's mission and
rejects unknown keys. This one is about how this screen shows things.
It holds the site's location, so like config.yaml it stays out of git.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import yaml

from .link import clean_address
from .site import LatLon, valid_latlon
from .tiles import TileSource, check_source

STYLES = ("dark", "satellite")
HEADER = """\
# Kestrel Control settings for this computer. Safe to edit by hand.
# home: [lat, lon] of the take-off point. Leave as null to learn it from the
#   drone or the alert log. Set it to pin the map to a known spot.
# tiles: where satellite imagery comes from. Any {z}/{x}/{y} tile server
#   works; keep the credit accurate for the imagery you use.
# address, last_home and map_style are written by the app.
"""


@dataclass
class Settings:
    home: LatLon | None = None
    last_home: LatLon | None = None
    map_style: str = "dark"
    address: str | None = None      # MAVLink address last typed in; None: the usual one
    tiles: TileSource = field(default_factory=TileSource)
    problems: list[str] = field(default_factory=list)


def load(path: str) -> Settings:
    s = Settings()
    if not path or not os.path.exists(path):
        return s
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError) as e:
        s.problems.append(f"could not read {os.path.basename(path)}: {e}")
        return s
    if not isinstance(data, dict):
        s.problems.append(f"{os.path.basename(path)} should be a set of key: value lines")
        return s
    if data.get("home") is not None:
        s.home = valid_latlon(data["home"])
        if s.home is None:
            s.problems.append("home must be [lat, lon] in degrees; ignoring it")
    if data.get("last_home") is not None:
        s.last_home = valid_latlon(data["last_home"])
    if data.get("map_style") in STYLES:
        s.map_style = data["map_style"]
    if data.get("address"):
        try:
            s.address = clean_address(str(data["address"]))
        except ValueError:
            s.problems.append("address is not a MAVLink address; using the usual one")
    t = data.get("tiles")
    if isinstance(t, dict):
        try:
            src = TileSource(name=str(t.get("name", TileSource.name)),
                             url=str(t.get("url", TileSource.url)),
                             credit=str(t.get("credit", TileSource.credit)),
                             max_zoom=int(t.get("max_zoom", TileSource.max_zoom)))
        except (TypeError, ValueError):
            src, bad = None, ["tiles.max_zoom must be a whole number"]
        else:
            bad = check_source(src)
        if bad:
            s.problems += bad + ["using the default Esri World Imagery tiles"]
        else:
            s.tiles = src
    return s


def save(s: Settings, path: str) -> None:
    """Rewrites the file, keeping the user's home and tile choice."""
    data = {
        "home": list(s.home) if s.home else None,
        "tiles": {"name": s.tiles.name, "url": s.tiles.url,
                  "credit": s.tiles.credit, "max_zoom": s.tiles.max_zoom},
        "last_home": [round(v, 7) for v in s.last_home] if s.last_home else None,
        "map_style": s.map_style,
        "address": s.address,
    }
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(HEADER)
        yaml.safe_dump(data, f, sort_keys=False, allow_unicode=True)
    os.replace(tmp, path)
