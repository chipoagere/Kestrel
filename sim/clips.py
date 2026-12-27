#!/usr/bin/env python3
"""
Measure an animation file (.dae) before Gazebo uses it: how tall is the
person, how long is the clip, and how high must the hips be in each frame
for the feet to touch the ground?

    python3 sim/clips.py sim/actors/dig.dae

Why the last one matters: Gazebo puts the actor's *hips* at the height we ask
for and ignores the hip height stored in the clip. Standing hips are about
1 m up, crouching hips much lower, so one fixed height would leave a
crouching person floating. sim/animated.py uses hip_heights() instead.
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import numpy as np

NS = "{http://www.collada.org/2005/11/COLLADASchema}"
# Tallest the body gets in the clip. Low end allows for someone who stays
# crouched throughout; outside this the file's scale is wrong.
HEIGHT_RANGE_M = (0.7, 2.2)


class ClipError(ValueError):
    """The file can't be used as a person; the message says why."""


@dataclass
class Clip:
    path: str
    length_s: float
    height_m: float          # tallest the body gets, head to lowest point
    times: np.ndarray        # seconds, one per frame, as in the file: Gazebo
                             # repeats a clip from 0 to its last frame
    hip_heights: np.ndarray  # metres the hips must be up, one per frame
    travel_m: float          # how far the hips move along the ground
    turn_rad: float = 0.0    # how far the body has turned by the end (left = +)

    def hip_at(self, t: float) -> float:
        """Hip height at t seconds; the clip repeats."""
        return float(np.interp(t % self.length_s, self.times, self.hip_heights))

    def unturn_at(self, t: float) -> float:
        """Yaw to add at t so a clip that curves (Mixamo's "Arc" walks) keeps
        facing one way instead of snapping back at every repeat."""
        return -self.turn_rad * (t % self.length_s) / self.length_s

    def problems(self) -> list[str]:
        lo, hi = HEIGHT_RANGE_M
        if not lo <= self.height_m <= hi:
            return [f"the person is {self.height_m:.2f} m tall; the file's scale is wrong"]
        return []


def _floats(text) -> np.ndarray:
    return np.array((text or "").split(), dtype=float)


def _source(parent, source_id: str) -> np.ndarray:
    s = parent.find(f".//{NS}source[@id='{source_id.lstrip('#')}']")
    if s is None:
        raise ClipError(f"missing data '{source_id}'")
    names = s.find(f"{NS}Name_array")
    if names is None:
        names = s.find(f"{NS}IDREF_array")
    if names is not None:
        return np.array((names.text or "").split())
    return _floats(s.find(f"{NS}float_array").text)


def _node_matrix(node) -> np.ndarray:
    m = np.eye(4)
    for c in node:
        tag = c.tag.removeprefix(NS)
        if tag == "matrix":
            m = m @ _floats(c.text).reshape(4, 4)
        elif tag == "translate":
            t = np.eye(4)
            t[:3, 3] = _floats(c.text)
            m = m @ t
        elif tag == "scale":
            m = m @ np.diag([*_floats(c.text), 1.0])
        elif tag == "rotate":
            x, y, z, deg = _floats(c.text)
            a, k = np.radians(deg), np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
            r = np.eye(4)
            r[:3, :3] = np.eye(3) + np.sin(a) * k + (1 - np.cos(a)) * (k @ k)
            m = m @ r
    return m


def _input(parent, semantic: str) -> str:
    for i in parent.findall(f"{NS}input"):
        if i.get("semantic") == semantic:
            return i.get("source")
    raise ClipError(f"missing {semantic} data")


def _animations(root) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Joint node id -> (key times, 4x4 matrix per key)."""
    out = {}
    for anim in root.iter(f"{NS}animation"):
        for ch in anim.findall(f"{NS}channel"):
            node_id, _, prop = ch.get("target").partition("/")
            sampler = anim.find(f"{NS}sampler[@id='{ch.get('source').lstrip('#')}']")
            if sampler is None:
                continue
            times = _source(anim, _input(sampler, "INPUT"))
            values = _source(anim, _input(sampler, "OUTPUT"))
            if values.size != 16 * times.size:
                raise ClipError(f"'{node_id}/{prop}' isn't stored as whole matrices "
                                "(re-export with matrix transforms)")
            out[node_id] = (times, values.reshape(-1, 4, 4))
    return out


def _skin(root):
    """All skinned vertices: list of (points Nx4, joint names, inverse binds, weights NxJ)."""
    skins = []
    for skin in root.iter(f"{NS}skin"):
        geom = root.find(f".//{NS}geometry[@id='{skin.get('source').lstrip('#')}']")
        if geom is None:
            continue
        verts = geom.find(f".//{NS}vertices")
        pts = _source(geom, _input(verts, "POSITION")).reshape(-1, 3)
        pts = np.c_[pts, np.ones(len(pts))]
        bsm = skin.find(f"{NS}bind_shape_matrix")
        if bsm is not None:
            pts = pts @ _floats(bsm.text).reshape(4, 4).T
        joints = skin.find(f"{NS}joints")
        names = _source(skin, _input(joints, "JOINT"))
        inv = _source(skin, _input(joints, "INV_BIND_MATRIX")).reshape(-1, 4, 4)
        vw = skin.find(f"{NS}vertex_weights")
        wsrc = _source(skin, _input(vw, "WEIGHT"))
        offs = {i.get("semantic"): int(i.get("offset")) for i in vw.findall(f"{NS}input")}
        v = np.array(vw.find(f"{NS}v").text.split(), dtype=int).reshape(-1, max(offs.values()) + 1)
        counts = np.array(vw.find(f"{NS}vcount").text.split(), dtype=int)
        w = np.zeros((len(pts), len(names)))
        np.add.at(w, (np.repeat(np.arange(len(counts)), counts), v[:, offs["JOINT"]]),
                  wsrc[v[:, offs["WEIGHT"]]])
        skins.append((pts, names, inv, w))
    return skins


def load(path: str) -> Clip:
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        raise ClipError(f"not a readable .dae file ({e})") from None
    anims, skins = _animations(root), _skin(root)
    if not skins:
        raise ClipError("it has no body (download it from Mixamo 'With Skin')")
    if not anims:
        raise ClipError("it has no animation")

    unit = root.find(f".//{NS}asset/{NS}unit")
    metre = float(unit.get("meter", 1)) if unit is not None else 1.0
    up_tag = root.findtext(f".//{NS}asset/{NS}up_axis", "Y_UP").strip()
    up = {"X_UP": 0, "Y_UP": 1, "Z_UP": 2}[up_tag]

    parent, nodes = {}, {}
    scene = root.find(f".//{NS}visual_scene")
    if scene is None:
        raise ClipError("it has no scene")

    def walk(node, above):
        for n in node.findall(f"{NS}node"):
            key = n.get("id") or f"_{len(nodes)}"
            nodes[key], parent[key] = n, above
            walk(n, key)
    walk(scene, None)
    static = {k: _node_matrix(n) for k, n in nodes.items()}
    by_sid = {n.get("sid") or k: k for k, n in nodes.items()} | {k: k for k in nodes}
    hips = next((k for k, n in nodes.items() if n.get("type") == "JOINT"), None)
    if hips is None:
        raise ClipError("it has no skeleton")

    times = max((t for t, _ in anims.values()), key=len)
    if len(times) < 2:
        raise ClipError("the animation has only one frame")
    lows, tops, path_xy, hip_turns = [], [], [], []
    ground = [a for a in range(3) if a != up]
    for t in times:
        world = {}
        for k in nodes:      # parents always come first
            m = static[k]
            if k in anims:
                kt, km = anims[k]
                m = km[min(int(np.searchsorted(kt, t - 1e-6)), len(kt) - 1)]
            world[k] = m if parent[k] is None else world[parent[k]] @ m
        hip = world[hips][:3, 3]
        low, top = np.inf, -np.inf
        for pts, names, inv, w in skins:
            mats = np.stack([world[by_sid[str(n)]] @ i for n, i in zip(names, inv)])
            z = np.einsum("nj,jk,nk->n", w, mats[:, up, :], pts)
            low, top = min(low, z.min()), max(top, z.max())
        lows.append((hip[up] - low) * metre)
        tops.append((top - low) * metre)
        path_xy.append(hip[ground] * metre)
        hip_turns.append(world[hips][:3, :3])
    path_xy = np.array(path_xy)
    # Rotation from the first frame to the last, about the up axis.
    r = hip_turns[-1] @ np.linalg.inv(hip_turns[0])
    a, b = (up + 1) % 3, (up + 2) % 3
    turn = float(np.arctan2(r[b, a] - r[a, b], r[a, a] + r[b, b]))
    return Clip(path=path, length_s=float(times[-1]), height_m=float(max(tops)),
                times=np.asarray(times), hip_heights=np.array(lows),
                travel_m=float(np.linalg.norm(path_xy[-1] - path_xy[0])), turn_rad=turn)


def main() -> int:
    bad = 0
    for path in sys.argv[1:]:
        try:
            c = load(path)
        except (ClipError, OSError) as e:
            print(f"{path}: can't be used: {e}")
            bad = 1
            continue
        print(f"{path}: {c.length_s:.1f} s, {c.height_m:.2f} m tall, hips "
              f"{c.hip_heights.min():.2f}-{c.hip_heights.max():.2f} m up, moves {c.travel_m:.2f} m"
              + "".join(f"\n  PROBLEM: {p}" for p in c.problems()))
        bad |= bool(c.problems())
    return bad


if __name__ == "__main__":
    sys.exit(main())
