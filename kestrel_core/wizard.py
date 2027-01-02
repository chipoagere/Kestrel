"""
Interactive setup: asks for the mission settings before anything flies.

`ask` and `out` are passed in (default input/print) so tests can drive the
wizard with scripted answers instead of a keyboard.
"""
from __future__ import annotations

import copy
import os

import yaml

from . import config as c
from . import gps_site

KIND_LABELS = {
    "work_area": "work area (authorised people expected)",
    "restricted": "restricted (nobody should be here)",
    "fence_buffer": "fence buffer (strip along the fence)",
}


class Wizard:
    def __init__(self, ask=input, out=print, sites: str | None = None):
        """sites: the folder of GPS sites made in Kestrel Control, if any."""
        self.sites = sites
        self.ask = ask
        self.out = out

    # ---------- single questions: each one re-asks until the answer is valid ----------

    def _raw(self, question: str, default: str) -> str:
        hint = f" [{default}]" if default else ""
        answer = self.ask(f"{question}{hint}: ").strip()
        return answer if answer else default

    def number(self, name: str, question: str, default: float) -> float:
        low, high, unit = c.RANGES[name]
        while True:
            text = self._raw(f"{question} ({low}-{high} {unit})", _fmt(default))
            try:
                value = float(text)
            except ValueError:
                self.out(f"  '{text}' isn't a number, try again.")
                continue
            problems = c.check_number(name, value)
            if not problems:
                return value
            self.out(f"  {problems[0]}")

    def points(self, label: str, question: str, default) -> list[tuple[float, float]]:
        while True:
            text = self._raw(question, format_points(default) if default else "")
            try:
                pts = parse_points(text)
            except ValueError as e:
                self.out(f"  {e}")
                continue
            problems = c.check_polygon(label, pts)
            if not problems:
                return pts
            self.out(f"  {problems[0]}")

    def hours(self, name: str, question: str, default: str) -> str:
        while True:
            text = self._raw(question, default)
            problems = c.check_hours(name, text)
            if not problems:
                return text
            self.out(f"  {problems[0]}")

    def yes_no(self, question: str, default: bool) -> bool:
        while True:
            text = self._raw(question + " (y/n)", "y" if default else "n").lower()
            if text in ("y", "yes"):
                return True
            if text in ("n", "no"):
                return False
            self.out("  Please answer y or n.")

    def choice(self, question: str, options: dict[str, str], default: str) -> str:
        """options maps the key the user types to what it means."""
        for key, meaning in options.items():
            self.out(f"  {key}) {meaning}")
        while True:
            text = self._raw(question, default).lower()
            if text in options:
                return text
            self.out(f"  Choose one of: {', '.join(options)}")

    # ---------- zones ----------

    def zone(self, existing_names: set[str]) -> c.Zone:
        while True:
            name = self.ask("  Zone name (e.g. pit 2 workings): ").strip()
            if not name:
                self.out("  A zone needs a name.")
            elif name in existing_names:
                self.out(f"  There is already a zone called '{name}'.")
            else:
                break
        kinds = list(c.ZONE_KINDS)
        picked = self.choice("  Zone type", {str(i + 1): KIND_LABELS[k] for i, k in enumerate(kinds)}, "1")
        kind = kinds[int(picked) - 1]
        pts = self.points(f"zone '{name}'", "  Corners as north,east; north,east; ...", None)
        return c.Zone(name, kind, pts)

    def zones(self, current: list[c.Zone]) -> list[c.Zone]:
        zones = copy.deepcopy(current)
        if zones:
            self.out("Current zones:")
            for z in zones:
                self.out(f"  - {z.name} ({z.kind}): {format_points(z.points)}")
            if not self.yes_no("Keep these zones?", True):
                zones = []
        while self.yes_no("Add a zone?", False):
            zones.append(self.zone({z.name for z in zones}))
        return zones

    # ---------- GPS sites ----------

    def site(self, current: str) -> str:
        """Pick a fence made of GPS pins, or "" for metres from take-off.
        Only asked if there is a saved site to pick."""
        ready = {}
        for path in gps_site.saved_sites(self.sites) if self.sites else []:
            try:
                site = gps_site.load(path)
            except ValueError as e:
                self.out(f"  ({e})")
                continue
            if site.confirmed:
                ready[path] = f"GPS fence '{site.name}' ({len(site.pins)} pins)"
            else:
                self.out(f"  ('{site.name}' isn't confirmed yet: open SITE in Kestrel Control)")
        if not ready:
            return ""
        options = {str(i + 1): text for i, text in enumerate(ready.values())}
        options["m"] = "type distances in metres from take-off"
        paths = list(ready)
        default = str(paths.index(current) + 1) if current in paths else "m" if not current else "1"
        picked = self.choice("Which perimeter?", options, default)
        return "" if picked == "m" else paths[int(picked) - 1]

    # ---------- the full questionnaire ----------

    def collect(self, base: c.Config) -> c.Config:
        """Ask everything, using `base` for the defaults, until the whole
        config is valid. Some problems only show up when values are combined
        (e.g. home outside the fence), so we check again at the end."""
        cfg = copy.deepcopy(base)
        while True:
            self.out("\n--- Flight ---")
            cfg.patrol_altitude_m = self.number(
                "patrol_altitude_m", "Patrol altitude", cfg.patrol_altitude_m)
            cfg.site_file = self.site(cfg.site_file)
            if not cfg.site_file:
                self.out("Perimeter: points as (north, east) metres from take-off, in order around the edge.")
                cfg.perimeter = self.points(
                    "perimeter", "Perimeter, e.g. 30,0; 40,25; 15,45; 0,0", cfg.perimeter)
                cfg.geofence_margin_m = self.number(
                    "geofence_margin_m", "Geofence margin outside the perimeter", cfg.geofence_margin_m)
            self._rest(cfg)
            if not cfg.site_file:           # zones are in metres from take-off too
                cfg.zones = self.zones(cfg.zones)

            problems = c.validate(cfg)
            if not problems:
                return cfg
            self.out("\nThese settings don't work together:")
            for p in problems:
                self.out(f"  - {p}")
            self.out("Let's go through them again (your answers are kept as defaults).")

    def _rest(self, cfg: c.Config) -> None:
        """The questions that are the same for both kinds of perimeter."""
        cfg.battery_return_pct = self.number(
            "battery_return_pct", "Return home when battery reaches", cfg.battery_return_pct)
        cfg.scan_speed_dps = self.number(
            "scan_speed_dps", "Scan turn speed at waypoints", cfg.scan_speed_dps)

        self.out("\n--- Investigating people ---")
        cfg.standoff_m = self.number(
            "standoff_m", "Standoff distance from people", cfg.standoff_m)
        cfg.min_investigate_alt_m = self.number(
            "min_investigate_alt_m", "Minimum altitude while investigating", cfg.min_investigate_alt_m)
        cfg.observe_seconds = self.number(
            "observe_seconds", "Seconds to record a suspicious person", cfg.observe_seconds)
        cfg.lost_timeout_s = self.number(
            "lost_timeout_s", "Give up if the person is out of view for (seconds)", cfg.lost_timeout_s)

        self.out("\n--- Site ---")
        cfg.working_hours = self.hours(
            "working_hours", "Working hours (24h, e.g. 06:00-18:00; overnight like 22:00-06:00 is fine)",
            cfg.working_hours)


# ---------- helpers ----------

def _fmt(v: float) -> str:
    return f"{v:g}"


def format_points(pts) -> str:
    return "; ".join(f"{_fmt(n)},{_fmt(e)}" for n, e in pts)


def parse_points(text: str) -> list[tuple[float, float]]:
    pts = []
    for chunk in text.split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = [p.strip() for p in chunk.split(",")]
        if len(parts) != 2:
            raise ValueError(f"'{chunk}' should be north,east (two numbers with a comma)")
        try:
            pts.append((float(parts[0]), float(parts[1])))
        except ValueError:
            raise ValueError(f"'{chunk}' should be two numbers") from None
    return pts


def summary(cfg: c.Config) -> str:
    lines = [
        f"  Patrol altitude      {_fmt(cfg.patrol_altitude_m)} m",
        *([f"  GPS fence            {cfg.site_file}"] if cfg.site_file else
          [f"  Perimeter            {format_points(cfg.perimeter)}",
           f"  Geofence margin      {_fmt(cfg.geofence_margin_m)} m"]),
        f"  Battery return at    {_fmt(cfg.battery_return_pct)} %",
        f"  Scan speed           {_fmt(cfg.scan_speed_dps)} deg/s",
        f"  Standoff distance    {_fmt(cfg.standoff_m)} m",
        f"  Min investigate alt  {_fmt(cfg.min_investigate_alt_m)} m",
        f"  Observe for          {_fmt(cfg.observe_seconds)} s",
        f"  Lost-person timeout  {_fmt(cfg.lost_timeout_s)} s",
        f"  Working hours        {cfg.working_hours}",
        f"  Zones                {len(cfg.zones) or 'none'}",
    ]
    lines += [f"    - {z.name} ({z.kind}): {format_points(z.points)}" for z in cfg.zones]
    return "\n".join(lines)


def setup(path: str, ask=input, out=print, sites: str | None = None) -> c.Config:
    """Return a valid config, asking the user as needed, and save it."""
    w = Wizard(ask, out, sites)
    base = c.Config()
    if os.path.exists(path):
        try:
            saved = c.load(path)
        except (c.ConfigError, yaml.YAMLError, OSError) as e:
            out(f"Saved settings in {path} can't be used:\n{e}")
            out("Starting from defaults instead.")
        else:
            out(f"Saved settings found in {path}:\n{summary(saved)}")
            pick = w.choice("Use these settings?",
                            {"u": "use as they are", "e": "edit them", "n": "start new from defaults"}, "u")
            if pick == "u":
                return saved
            if pick == "e":
                base = saved
    else:
        out("No saved settings yet; let's set up the mission. Press Enter to accept a [default].")

    cfg = w.collect(base)
    c.save(cfg, path)
    out(f"\nSaved to {path}:\n{summary(cfg)}")
    return cfg
