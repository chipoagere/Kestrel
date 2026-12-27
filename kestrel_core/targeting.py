"""
Where is that person on the ground, and where should the drone go to watch them?

Frames used throughout:
  * Local NED: (north, east) metres from home, altitude in metres above home.
  * Heading: degrees clockwise from north (0 = north, 90 = east).
  * Gimbal pitch: degrees, 0 = level with the horizon, -90 = straight down.

Assumptions (fine for a rough position, which is all we need):
  * The ground is flat and at the same height as home.
  * The gimbal holds the camera level in roll and points the same way as the
    drone's nose (gimbal yaw 0), so camera heading = drone heading.
  * The camera is an ideal pinhole with square pixels and no lens distortion.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

from . import geometry

Point = tuple[float, float]


@dataclass
class CameraModel:
    width: int
    height: int
    hfov_deg: float

    @property
    def focal_px(self) -> float:
        # Pinhole camera: half the image width spans half the field of view,
        # so tan(hfov/2) = (width/2) / focal_length.
        return (self.width / 2) / math.tan(math.radians(self.hfov_deg) / 2)


def to_other_lens(u: float, v: float, a: CameraModel, b: CameraModel) -> Point:
    """Where a point seen at pixel (u, v) by camera `a` appears in camera `b`.

    Only for two lenses at the same spot pointing the same way: then the
    picture is the same, just scaled about the centre by the focal lengths.
    """
    k = b.focal_px / a.focal_px
    return b.width / 2 + (u - a.width / 2) * k, b.height / 2 + (v - a.height / 2) * k


def pixel_to_ground(u: float, v: float, cam: CameraModel, drone: Point, alt: float,
                    heading_deg: float, pitch_deg: float,
                    max_range_m: float = 200.0) -> Point | None:
    """Estimate the ground (north, east) seen at pixel (u, v).

    Use the bottom-centre of a person's box: their feet are on the ground,
    their head is not. Returns None if that pixel looks at or above the
    horizon, or the hit point is so far away that the estimate is meaningless.
    """
    if alt <= 0:
        return None
    f = cam.focal_px
    # 1. Pixel -> direction in the camera's own frame. x is how far right of
    #    centre, y how far below centre, both per unit of "straight ahead".
    x = (u - cam.width / 2) / f
    y = (v - cam.height / 2) / f

    # 2. Tilt that direction by the gimbal pitch to get it in a level frame
    #    (forward along the drone's heading, right, up). The camera's forward
    #    axis is (cos p, 0, sin p) and its "up" axis is (-sin p, 0, cos p);
    #    image-down is minus "up", so the ray = forward + x*right - y*up.
    p = math.radians(pitch_deg)
    fwd = math.cos(p) + y * math.sin(p)
    right = x
    up = math.sin(p) - y * math.cos(p)

    # 3. The ray must point downward to hit the ground. Rays within ~3 degrees
    #    of the horizon hit absurdly far away from tiny pixel errors.
    norm = math.sqrt(fwd * fwd + right * right + up * up)
    if up / norm > -0.05:
        return None

    # 4. Stretch the ray until it has dropped `alt` metres: that's the ground.
    t = alt / -up
    ahead, side = t * fwd, t * right
    if math.hypot(ahead, side) > max_range_m:
        return None

    # 5. Rotate (ahead, side) by the heading into north/east and add the
    #    drone's own position.
    h = math.radians(heading_deg)
    north = drone[0] + ahead * math.cos(h) - side * math.sin(h)
    east = drone[1] + ahead * math.sin(h) + side * math.cos(h)
    return north, east


def bearing_deg(frm: Point, to: Point) -> float:
    """Compass heading from one point to another, 0-360."""
    return math.degrees(math.atan2(to[1] - frm[1], to[0] - frm[0])) % 360


def gimbal_pitch_to(alt: float, horizontal_dist: float) -> float:
    """Pitch that aims the camera centre at a point on the ground.
    tan(depression) = height / horizontal distance."""
    return -math.degrees(math.atan2(alt, max(horizontal_dist, 0.1)))


def plan_standoff(drone: Point, person: Point, standoff_m: float,
                  allowed: Callable[[Point], bool],
                  buffer_m: float = 2.0, step_deg: float = 15.0) -> Point | None:
    """Pick a point to watch `person` from, at least standoff_m away.

    First choice: the point on the line from the person towards the drone,
    standoff + buffer away. Flying there moves straight towards (or away
    from) the person and stops short, so the path never gets closer than the
    standoff. The buffer absorbs position drift and the person shuffling.

    If that point is outside the geofence (`allowed` says no), try points
    around a circle of the same radius, nearest first, keeping only those
    whose straight-line path from the drone doesn't cut inside the circle.
    Returns None if nowhere works; the caller should give up and resume.
    """
    radius = standoff_m + buffer_m
    dn, de = drone[0] - person[0], drone[1] - person[1]
    dist = math.hypot(dn, de)
    # Directly overhead: any direction is equally good; pick north.
    base = math.atan2(de, dn) if dist > 1e-6 else 0.0

    # Already inside the circle: the only safe move is straight out, because
    # any sideways path would stay inside for part of the way.
    offsets = [0.0] if dist < radius else _alternating(step_deg)
    for off in offsets:
        a = base + math.radians(off)
        point = (person[0] + radius * math.cos(a), person[1] + radius * math.sin(a))
        if not allowed(point):
            continue
        if off != 0.0 and geometry.distance_to_segment(person, drone, point) < standoff_m:
            continue
        return point
    return None


def _alternating(step: float):
    """0, +step, -step, +2*step, ... up to 180: nearest alternatives first."""
    yield 0.0
    k = 1
    while k * step <= 180:
        yield k * step
        if k * step < 180:
            yield -k * step
        k += 1
