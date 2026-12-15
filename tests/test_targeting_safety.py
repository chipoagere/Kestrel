import math

import pytest

from kestrel_core import geometry
from kestrel_core.config import Config
from kestrel_core.safety import SafetyGate
from kestrel_core.targeting import (CameraModel, bearing_deg, gimbal_pitch_to,
                                    pixel_to_ground, plan_standoff)

CAM = CameraModel(640, 480, 90.0)   # 90 deg FOV: focal length = 320 px, easy maths
CENTRE = (320, 240)


def test_focal_length():
    assert CAM.focal_px == pytest.approx(320)


def test_straight_down_centre_is_under_drone():
    n, e = pixel_to_ground(*CENTRE, CAM, (5, 7), alt=10, heading_deg=0, pitch_deg=-90)
    assert (n, e) == (pytest.approx(5), pytest.approx(7))


@pytest.mark.parametrize("heading,expected", [(0, (10, 0)), (90, (0, 10)), (180, (-10, 0)), (270, (0, -10))])
def test_45_degrees_down_lands_alt_metres_ahead(heading, expected):
    n, e = pixel_to_ground(*CENTRE, CAM, (0, 0), alt=10, heading_deg=heading, pitch_deg=-45)
    assert n == pytest.approx(expected[0], abs=1e-6)
    assert e == pytest.approx(expected[1], abs=1e-6)


def test_right_of_centre_is_to_the_right_of_heading():
    # Looking straight down, facing north: right of the image is east.
    n, e = pixel_to_ground(320 + 160, 240, CAM, (0, 0), alt=10, heading_deg=0, pitch_deg=-90)
    assert n == pytest.approx(0, abs=1e-6)
    assert e == pytest.approx(5)   # 160 px / 320 px focal * 10 m


def test_lower_in_image_is_closer():
    far = pixel_to_ground(320, 240, CAM, (0, 0), 10, 0, -30)
    near = pixel_to_ground(320, 400, CAM, (0, 0), 10, 0, -30)
    assert near[0] < far[0]


def test_level_camera_cannot_see_ground_at_centre():
    assert pixel_to_ground(*CENTRE, CAM, (0, 0), 10, 0, 0) is None
    assert pixel_to_ground(320, 0, CAM, (0, 0), 10, 0, -10) is None   # above horizon


def test_pointing_gimbal_puts_target_in_centre():
    # Aim at a point 20 m east from 10 m up; the centre pixel should map back to it.
    pitch = gimbal_pitch_to(10, 20)
    heading = bearing_deg((0, 0), (0, 20))
    assert heading == pytest.approx(90)
    n, e = pixel_to_ground(*CENTRE, CAM, (0, 0), 10, heading, pitch)
    assert (n, e) == (pytest.approx(0, abs=1e-6), pytest.approx(20))


def anywhere(_):
    return True


def test_standoff_direct_point_on_line_towards_drone():
    p = plan_standoff(drone=(0, 0), person=(50, 0), standoff_m=15, allowed=anywhere)
    assert p == (pytest.approx(33), pytest.approx(0, abs=1e-9))   # 15 + 2 m buffer


def test_standoff_moves_away_if_person_too_close():
    p = plan_standoff(drone=(0, 0), person=(5, 0), standoff_m=15, allowed=anywhere)
    assert math.dist(p, (5, 0)) == pytest.approx(17)
    assert p[0] < 0


def test_standoff_goes_around_geofence_without_cutting_the_circle():
    person = (50, 0)
    drone = (0, 0)
    # Forbid the direct point (south of the person).
    blocked = lambda pt: not (pt[0] < 40 and abs(pt[1]) < 3)
    p = plan_standoff(drone, person, 15, blocked)
    assert p is not None and blocked(p)
    assert math.dist(p, person) == pytest.approx(17)
    assert geometry.distance_to_segment(person, drone, p) >= 15


def test_standoff_none_when_nothing_allowed():
    assert plan_standoff((0, 0), (50, 0), 15, lambda _: False) is None


def test_gate_rules():
    gate = SafetyGate(Config())
    assert gate.check_target(20, 20, 10, investigating=False) == []
    assert any("geofence" in p for p in gate.check_target(500, 0, 10, investigating=False))
    assert any("below" in p for p in gate.check_target(20, 20, 7, investigating=True))
    assert gate.check_target(20, 20, 7, investigating=False) == []   # patrol may be lower
    assert any("below" in p for p in gate.check_target(20, 20, 3, investigating=False))
    assert any("above" in p for p in gate.check_target(20, 20, 150, investigating=False))
    assert any("person" in p for p in gate.check_target(20, 20, 10, investigating=True, people=[(25, 20)]))
    assert any("finite" in p for p in gate.check_target(math.nan, 0, 10, investigating=False))


def test_position_ok_has_drift_tolerance():
    gate = SafetyGate(Config(perimeter=[(0, 0), (10, 0), (10, 10), (0, 10)], geofence_margin_m=5))
    assert gate.position_ok(17, 5)          # 7 m out: margin 5 + 3 tolerance
    assert not gate.position_ok(19, 5)
