"""The zoomed view: same person, right place, and never in the way of the wide view."""
import math
import os
import threading
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from kestrel_core import config as c
from kestrel_core.assessment import PPE
from kestrel_core.flight import Telemetry
from kestrel_core.mission import State
from kestrel_core.perception import Detection, FrameReport, Perception, ZoomReader, match_zoom
from kestrel_core.targeting import CameraModel, gimbal_pitch_to, pixel_to_ground, to_other_lens
from tests.test_mission import Rig

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIM = c.load(os.path.join(ROOT, "sim", "kestrel_sim.yaml"))
WIDE = CameraModel(640, 480, SIM.camera["hfov_deg"])
ZOOM = CameraModel(1280, 960, SIM.camera["zoom_hfov_deg"])


def pixel_of(point, cam, drone, alt, heading, pitch, up=0.0):
    """Project a world point into the picture: the reverse of pixel_to_ground."""
    h, p = math.radians(heading), math.radians(pitch)
    dn, de, dz = point[0] - drone[0], point[1] - drone[1], up - alt
    fwd, right = dn * math.cos(h) + de * math.sin(h), -dn * math.sin(h) + de * math.cos(h)
    depth = fwd * math.cos(p) + dz * math.sin(p)
    down = fwd * math.sin(p) - dz * math.cos(p)
    return cam.width / 2 + cam.focal_px * right / depth, cam.height / 2 + cam.focal_px * down / depth


def det(tid, box):
    return Detection(tid, box, 0.9, (50, 5), PPE())


# ---------- settings match the simulator ----------

def test_config_matches_the_cameras_in_the_world_file():
    """If these drift apart, every position estimate in the simulator is wrong."""
    root = ET.parse(os.path.join(ROOT, "sim", "worlds", "kestrel_site.sdf")).getroot()
    sensors = [s for s in root.iter("sensor") if s.get("type") == "camera" or s.get("action") == "modify"]
    fov = [math.degrees(float(s.findtext("camera/horizontal_fov"))) for s in sensors]
    assert fov == pytest.approx([SIM.camera["hfov_deg"], SIM.camera["zoom_hfov_deg"]], abs=0.05)
    assert int(sensors[1].findtext("plugin/udp_port")) == SIM.camera["zoom_udp_port"]


def test_older_configs_have_no_zoom():
    assert c.from_dict({"camera": {"udp_port": 5600, "hfov_deg": 90}}).camera["zoom_udp_port"] == 0


@pytest.mark.parametrize("bad, word", [({"zoom_udp_port": 5600}, "differ"), ({"zoom_hfov_deg": 120}, "narrower"),
                                       ({"zoom_udp_port": 70000}, "zoom_udp_port")])
def test_bad_zoom_settings_rejected(bad, word):
    with pytest.raises(c.ConfigError, match=word):
        c.from_dict({"camera": {"zoom_udp_port": 5601, **bad}})


# ---------- positions and size ----------

@pytest.mark.parametrize("cam", [WIDE, ZOOM])
@pytest.mark.parametrize("person", [(20, 5), (21.5, 6), (19, 3.5)])
def test_position_is_right_in_both_views(cam, person):
    drone, alt, heading = (4.0, 9.0), 10.0, 346.0
    pitch = gimbal_pitch_to(alt, 16.5)
    u, v = pixel_of(person, cam, drone, alt, heading, pitch)
    assert pixel_to_ground(u, v, cam, drone, alt, heading, pitch) == pytest.approx(person, abs=0.01)


def test_person_is_over_150_pixels_tall_from_the_watch_point():
    """Kestrel hovers standoff + 2 m away; a 1.7 m person must still fill 150 px."""
    dist = SIM.standoff_m + 2.0
    alt = max(SIM.patrol_altitude_m, SIM.min_investigate_alt_m)
    args = ((dist, 0), ZOOM, (0, 0), alt, 0, gimbal_pitch_to(alt, dist))
    assert pixel_of(*args)[1] - pixel_of(*args, up=1.7)[1] >= 150


def test_lens_conversion_agrees_with_projection():
    args = ((0, 0), 10, 0, -30)
    a, b = pixel_of((18, 1), WIDE, *args), pixel_of((18, 1), ZOOM, *args)
    assert to_other_lens(*a, WIDE, ZOOM) == pytest.approx(b, abs=1e-6)


# ---------- matching people between the views ----------

def zoomed(box):
    return [*to_other_lens(*box[:2], WIDE, ZOOM), *to_other_lens(*box[2:], WIDE, ZOOM)]


def test_each_person_gets_their_own_zoomed_box():
    left, right = det(1, (300, 220, 315, 265)), det(2, (330, 220, 345, 265))
    boxes = [zoomed(right.box), zoomed(left.box)]
    match_zoom([left, right], boxes, WIDE, ZOOM)
    assert left.zoom_box == pytest.approx(boxes[1]) and right.zoom_box == pytest.approx(boxes[0])


def test_someone_else_in_the_zoomed_view_is_not_the_target():
    target = det(1, (300, 220, 315, 265))
    match_zoom([target], [zoomed((340, 220, 355, 265))], WIDE, ZOOM)
    assert target.zoom_box is None


class FakeYolo:
    """Returns fixed zoomed boxes, in the shape ultralytics uses."""

    def __init__(self, boxes, error=None):
        self.boxes, self.error = boxes, error

    def predict(self, *a, **k):
        if self.error:
            raise self.error
        arr = np.array(self.boxes, dtype=float)
        return [type("R", (), {"boxes": type("B", (), {"xyxy": arr})()})()]


def perception(boxes=(), error=None):
    p = Perception(SIM, None, None, log=lambda m: None)
    p._zoom_reader = type("Z", (), {"newest": lambda self, now: np.zeros((960, 1280, 3), np.uint8)})()
    p._zoom_model = FakeYolo(boxes, error)
    return p


def test_zoom_only_runs_when_asked_and_gives_a_position():
    d = det(7, (310, 200, 325, 245))
    pose = Telemetry(north=0, east=0, alt=10, heading_deg=0, gimbal_pitch_deg=-30)
    p = perception([zoomed(d.box)])
    assert p._look_closer([d], pose, WIDE) is None and d.zoom_box is None
    p.set_zoom(True)
    assert p._look_closer([d], pose, WIDE).shape == (960, 1280, 3)
    expected = pixel_to_ground(317.5, 245, WIDE, (0, 0), 10, 0, -30)
    assert d.zoom_ground == pytest.approx(expected, abs=0.01)


def test_a_zoom_failure_never_stops_the_wide_view():
    p = perception(error=RuntimeError("boom"))
    p.set_zoom(True)
    assert p._look_closer([det(1, (0, 0, 5, 5))], Telemetry(), WIDE) is None
    assert p._look_closer([], Telemetry(), WIDE) is None        # stays off, no retry storm


def test_stale_zoom_pictures_are_ignored():
    z = ZoomReader(5601, threading.Event(), print)
    z._latest = (100.0, "picture")
    assert z.newest(100.3) == "picture" and z.newest(101) is None


# ---------- the mission ----------

def test_wide_for_patrol_zoomed_for_investigating(tmp_path):
    rig = Rig(tmp_path)
    seen = []
    rig.mission.set_zoom = lambda on: seen.append((rig.mission.state, on))
    for s in State:
        if s in (State.PATROL, State.SCAN, State.TAKEOFF, State.LANDED, State.MANUAL):
            rig.mission.start() if rig.mission.started is None else None
            rig.mission._enter(s)
    assert not any(on for _, on in seen)
    rig.mission._on_investigate = rig.mission._on_observe = lambda: None
    rig.mission._enter(State.INVESTIGATE)
    rig.mission._enter(State.OBSERVE)
    assert [on for _, on in seen[-2:]] == [True, True]
    rig.mission._enter(State.PATROL)
    assert seen[-1] == (State.PATROL, False)


def observing(tmp_path):
    """A mission in OBSERVE, with a zoom camera, whose zoomed view isn't up yet."""
    rig = Rig(tmp_path, camera=dict(SIM.camera))
    m = rig.mission
    m.started = rig.clock()
    wide = np.zeros((480, 640, 3), np.uint8)
    m.target_id = 1
    m.state = State.PATROL
    m._ingest(FrameReport(rig.clock.t, [det(1, (0, 0, 5, 5))], wide))
    m.assessments[1] = m.assessor.assess(m.tracks[1], 720)
    m._enter(State.OBSERVE)
    return rig, m, wide


def test_clip_waits_for_the_zoomed_view_and_saves_one_close_up(tmp_path):
    rig, m, wide = observing(tmp_path)
    zoom = np.zeros((960, 1280, 3), np.uint8)
    m._ingest(FrameReport(rig.clock.t, [det(1, (0, 0, 5, 5))], wide))
    assert not rig.alerts.recording                      # waiting for the zoom
    for _ in range(2):
        d = det(1, (0, 0, 5, 5))
        d.zoom_box = (10, 10, 60, 200)
        m._ingest(FrameReport(rig.clock.t, [d], wide, zoom_frame=zoom))
    assert m._clip_size == (1280, 960) and rig.alerts._clip_frames == 2
    assert len(list((tmp_path / "snaps").glob("*_zoom.jpg"))) == 1


def test_clip_uses_the_wide_view_if_the_zoom_never_comes(tmp_path):
    rig, m, wide = observing(tmp_path)
    rig.clock.t += 4
    m._ingest(FrameReport(rig.clock.t, [det(1, (0, 0, 5, 5))], wide))
    assert m._clip_size == (640, 480) and rig.alerts._clip_frames == 1


def test_close_up_is_used_only_when_it_shows_the_target(tmp_path):
    rig = Rig(tmp_path)
    m, zoom = rig.mission, np.zeros((960, 1280, 3), np.uint8)
    target, other = det(1, (0, 0, 5, 5)), det(2, (9, 9, 12, 12))
    other.zoom_box = (1, 1, 9, 9)
    m.target_id, m.last_report = 1, FrameReport(0, [target, other], None, zoom_frame=zoom)
    assert m._close_up() is None
    target.zoom_box = (10, 10, 60, 200)
    assert m._close_up() == (zoom, (10, 10, 60, 200))
