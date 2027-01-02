"""The animated test people: timing, the actor file, and the truth record."""
import json
import math
import os
import sys
import xml.etree.ElementTree as ET

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sim"))

import animated as an  # noqa: E402
import clips  # noqa: E402
import people  # noqa: E402
from kestrel_core import config, geometry, targeting  # noqa: E402

CFG = config.load(os.path.join(ROOT, "sim", "kestrel_sim.yaml"))
ZONES = {z.name: z for z in CFG.zones}


@pytest.fixture
def fake_clips(monkeypatch):
    """Stand-in measurements, so tests need no downloaded models. Hips go from
    1.0 m down to 0.5 m over a 2 s clip."""
    monkeypatch.setattr(an.clips, "load", lambda path: clips.Clip(
        path, 2.0, 1.7, np.array([0.0, 2.0]), np.array([1.0, 0.5]), 0.0))


def speeds(ss):
    return [math.dist((a.north, a.east), (b.north, b.east)) / (b.t - a.t) for a, b in zip(ss, ss[1:])]


def points(name, repeat=1):
    return [(s.north, s.east) for _, _, ss in an.lay_out(an.SCENARIOS[name], repeat).parts for s in ss]


# ---------- the scenarios do what they say ----------

def test_worker_stays_in_the_pit():
    assert all(geometry.point_in_polygon(p, ZONES["pit"].points) for p in points("worker"))


def test_pacer_stays_beside_the_fuel_store_for_over_a_minute_within_the_loiter_radius():
    played = an.lay_out(an.SCENARIOS["pace"])
    assert played.seconds == pytest.approx(90)
    pts = points("pace")
    fuel = ZONES["fuel store"].points
    assert all(not geometry.point_in_polygon(p, fuel) and geometry.distance_to_boundary(p, fuel) <= 2
               for p in pts)
    radius = config.default_assessment()["loiter_radius_m"]
    assert max(math.dist(a, b) for a in pts for b in pts) < radius


def test_runner_runs_fast_enough_for_the_running_rule_and_ends_at_the_fence():
    step, _, ss = an.lay_out(an.SCENARIOS["run"]).parts[0]
    assert max(speeds(ss)) == pytest.approx(4.0, rel=0.01)
    assert max(speeds(ss)) > config.default_assessment()["running_speed_mps"]
    assert (ss[-1].north, ss[-1].east) == pytest.approx((35, 20))


def test_lingerer_stays_within_reach_of_the_fence_rule():
    fence = CFG.behaviour["fences"][0]["points"]
    near = CFG.behaviour["near_fence"]
    assert all(geometry.distance_to_segment(p, *map(tuple, fence)) < near["distance_m"] for p in points("linger"))
    assert an.lay_out(an.SCENARIOS["linger"]).seconds > near["long_s"]


def test_passer_never_enters_a_zone():
    assert not any(geometry.point_in_polygon(p, z.points) for p in points("pass") for z in ZONES.values())


# ---------- the drone can see them ----------

def patrol_views(scan_deg=85):
    """(drone, heading) about once a second round one lap. On a slow simulator
    each waypoint's scan covers only about 85 of its 360 degrees, so that's
    all we count on."""
    views = []
    for a, b in zip([CFG.perimeter[-1]] + CFG.perimeter, CFG.perimeter):
        heading, length = targeting.bearing_deg(a, b), math.dist(a, b)
        views += [((a[0] + (b[0] - a[0]) * m / length, a[1] + (b[1] - a[1]) * m / length), heading)
                  for m in range(int(length))]
        views += [(b, heading + d) for d in range(0, scan_deg + 1, 6)]
    return views


def in_view(drone, heading, person, height=1.7):
    """Is the whole person, head to feet, in the wide camera's picture?"""
    cam, tilt, h = targeting.CameraModel(640, 480, CFG.camera["hfov_deg"]), math.radians(-CFG.gimbal_pitch_deg), \
        math.radians(heading)
    n, e = person[0] - drone[0], person[1] - drone[1]
    ahead, side = n * math.cos(h) + e * math.sin(h), e * math.cos(h) - n * math.sin(h)
    for z in (0, height):
        below = CFG.patrol_altitude_m - z
        depth = ahead * math.cos(tilt) + below * math.sin(tilt)
        if depth <= 0 or abs(side / depth * cam.focal_px) > 320 \
                or abs((below * math.cos(tilt) - ahead * math.sin(tilt)) / depth * cam.focal_px) > 240:
            return False
    return True


PLACES = {name: [(s.north, s.east) for _, _, ss in an.lay_out(sc).parts for s in ss]
          for name, sc in an.SCENARIOS.items()}
PLACES["run"] = [an.SCENARIOS["run"].steps[-1].points[0]]        # they start far outside on purpose
PLACES |= {"still worker": [people.PEOPLE["worker"]], "still intruder": [people.PEOPLE["intruder"]],
           "still walker at the fence": [people.WALK_TO]}


@pytest.mark.parametrize("name", PLACES)
def test_patrol_sees_everyone_for_several_seconds_a_lap(name):
    views = patrol_views()
    pts = PLACES[name]
    seconds = sum(in_view(d, h, p) for d, h in views for p in pts) / len(pts)
    assert seconds >= 9, f"{name} is in view for only {seconds:.0f} s a lap"


# ---------- timing ----------

@pytest.mark.parametrize("name", an.SCENARIOS)
def test_time_always_moves_forward(name):
    for _, _, ss in an.lay_out(an.SCENARIOS[name], repeat=2).parts:
        assert all(b.t > a.t for a, b in zip(ss, ss[1:]))


def test_turns_take_the_short_way_round():
    for _, _, ss in an.lay_out(an.SCENARIOS["worker"]).parts:
        assert max(abs(b.yaw - a.yaw) for a, b in zip(ss, ss[1:])) < math.pi


def test_repeating_from_another_place_vanishes_instead_of_teleporting():
    parts = an.lay_out(an.SCENARIOS["run"], repeat=2).parts
    assert [s.action for s, _, _ in parts] == ["run", "stand", an.GONE, "run", "stand"]
    assert an.GONE not in [s.action for s, _, _ in an.lay_out(an.SCENARIOS["worker"], repeat=2).parts]


# ---------- the actor given to Gazebo ----------

def actor(name, **kw):
    return ET.fromstring(an.actor_sdf("p1", an.lay_out(an.SCENARIOS[name], **kw), 100.0)).find("actor")


def poses(trajectory):
    return [[float(v) for v in w.findtext("pose").split()] for w in trajectory.findall("waypoint")]


def test_actor_is_hidden_before_and_after(fake_clips):
    t = actor("worker").find("script").findall("trajectory")
    assert all(p[2] == an.HIDDEN_Z for p in poses(t[0]) + poses(t[-1]))
    assert all(p[2] > 0 for p in poses(t[1]))
    # Gazebo freezes actors that don't loop, so it must loop, with a very long end.
    assert actor("worker").findtext("script/loop") == "true"
    assert float(t[-1].findall("waypoint")[-1].findtext("time")) > 86400


def test_gazebo_x_is_east_and_y_is_north(fake_clips):
    first = poses(actor("run").find("script").findall("trajectory")[1])[0]
    assert first[:2] == [20, 57]
    assert first[5] == pytest.approx(-math.pi / 2, abs=1e-3)      # facing south


def test_only_clips_that_travel_use_stride_matching(fake_clips):
    """Gazebo hangs if a clip that stays in place has interpolate_x on."""
    for name in an.SCENARIOS:
        for a in actor(name).findall("animation"):
            assert (a.findtext("interpolate_x") == "true") == (a.get("name") in ("walk", "run"))


def test_custom_file_is_both_body_and_movement(fake_clips):
    a = actor("dig")
    assert a.findtext("skin/filename") == a.findtext("animation/filename") == an.clip_path("dig")
    assert len(a.findall("animation")) == 1             # needs nothing from Fuel


def test_mixamo_people_face_where_they_go(fake_clips):
    """Mixamo figures face -y before turning, so facing = yaw - 90 degrees."""
    a, b = an.SCENARIOS["carry"].steps[0].points
    last = poses(actor("carry").find("script").findall("trajectory")[1])[-1]
    facing = last[5] - math.pi / 2
    going = math.atan2(b[0] - a[0], b[1] - a[1])
    assert math.cos(facing - going) == pytest.approx(1, abs=1e-6)
    climb = poses(actor("climb").find("script").findall("trajectory")[1])[0]
    assert math.sin(climb[5] - math.pi / 2) == pytest.approx(-1, abs=1e-6)   # south, at the fence


def test_a_curving_clip_is_straightened_out():
    c = clips.Clip("arc.dae", 2.0, 1.7, np.array([0.0, 2.0]), np.array([1.0, 1.0]), 1.0, turn_rad=0.5)
    # What the clip turns by, plus our correction, is always zero.
    for t in (0.0, 0.5, 1.9, 2.1, 3.9):
        assert 0.5 * (t % 2) / 2 + c.unturn_at(t) == pytest.approx(0)


def test_hips_follow_the_clip_so_feet_stay_down(fake_clips):
    t = actor("crouch").find("script").findall("trajectory")[1]
    z = {float(w.findtext("time")): float(w.findtext("pose").split()[2]) for w in t.findall("waypoint")}
    assert z[0.0] == pytest.approx(1.0)
    assert z[1.0] == pytest.approx(0.75)
    assert z[3.0] == pytest.approx(0.75)                # the clip repeats
    # Right up to the repeat they're still crouched, right after it they're up.
    assert z[1.995] == pytest.approx(0.5, abs=0.01) and z[2.005] == pytest.approx(1.0, abs=0.01)


# ---------- missing files ----------

def test_missing_custom_file_is_skipped_and_named(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(an, "CUSTOM_DIR", str(tmp_path))
    assert an.usable(["dig"]) == []
    assert "dig.dae" in capsys.readouterr().out
    (tmp_path / "dig.fbx").write_bytes(b"x")
    assert "convert_fbx.sh" in an.clip_problem("dig")
    (tmp_path / "dig.dae").write_text("not xml")
    assert "not a readable" in an.clip_problem("dig")


def test_wrong_scale_is_reported():
    c = clips.Clip("x.dae", 1, 170.0, np.array([0, 1]), np.array([1, 1]), 0)
    assert "scale" in c.problems()[0]


# ---------- the truth ----------

def make_truth(tmp_path, name="run", repeat=1):
    sc = an.SCENARIOS[name]
    return an.Truth(name, sc, an.lay_out(sc, repeat), "a1", 50.0, list(ZONES.values()), str(tmp_path))


def test_truth_says_who_did_what_where_and_when(tmp_path):
    t = make_truth(tmp_path)
    run, stand = t.data["actions"]
    assert (run["who"], run["action"], run["from"], run["to"]) == ("runner", "run", [57, 20], [35, 20])
    assert run["start_sim"] == 50 and run["end_sim"] == stand["start_sim"] == pytest.approx(56.1)
    assert stand["where"] == {"zones": [], "nearest_zone": "north fence strip", "metres_away": 3.0}
    assert make_truth(tmp_path, "worker").data["actions"][0]["where"] == {"zones": ["pit"]}


def test_truth_converts_to_real_time_when_the_simulator_runs_slow(tmp_path):
    t = make_truth(tmp_path)
    for sim in range(48, 75):                            # half speed
        t.tick(sim, 1000 + (sim - 48) * 2)
    t.save("finished")
    d = json.load(open(t.path))
    assert d["actions"][0]["start_real"] == pytest.approx(1004)
    assert d["actions"][0]["end_real"] == pytest.approx(1016.2)
    assert d["sim_speed"] == pytest.approx(0.5)


def test_truth_never_guesses_a_time_it_did_not_see(tmp_path):
    t = make_truth(tmp_path)
    t.tick(49, 1000)
    t.tick(52, 1003)
    t.save("stopped watching")
    a = json.load(open(t.path))["actions"][0]
    assert a["start_real"] == 1001 and a["end_real"] is None


def test_truth_is_invalid_after_a_simulator_reset(tmp_path):
    t = make_truth(tmp_path)
    t.tick(60, 1000)
    with pytest.raises(RuntimeError, match="reset"):
        t.tick(1, 1001)


def test_gone_time_is_not_in_the_truth(tmp_path):
    t = make_truth(tmp_path, repeat=2)
    assert [a["action"] for a in t.data["actions"]] == ["run", "stand", "run", "stand"]


def test_sim_time_reads_gazebo_output(monkeypatch):
    monkeypatch.setattr(an, "_gz", lambda *a, **k: "sim_time {\n  sec: 12\n  nsec: 500000000\n}\nreal_time {\n sec: 99\n}")
    assert an.sim_time() == 12.5
    monkeypatch.setattr(an, "_gz", lambda *a, **k: "sim_time {\n}\nreal_time {\n sec: 99\n}")
    assert an.sim_time() == 0
    monkeypatch.setattr(an, "_gz", lambda *a, **k: "")
    assert an.sim_time() is None


# ---------- the fallback ----------

def test_still_people_are_unchanged(monkeypatch):
    sent = []
    monkeypatch.setattr(people, "gz", lambda service, kind, req, *a: sent.append((service, req)) or True)
    monkeypatch.setattr(people.os.path, "exists", lambda p: True)
    people.spawn("m.sdf")
    people.clear()
    assert [s for s, _ in sent] == ["create"] * 3 + ["remove"] * 3
    assert 'name: "worker" pose: {position: {x: 4, y: 8, z: 0}}' in sent[0][1]


# ---------- going round for ever ----------

def test_gazebos_loop_matches_the_truth(fake_clips):
    """Gazebo repeats one round; the truth has many. They must stay in step."""
    for name, sc in an.SCENARIOS.items():
        if an.stands_still(sc):
            continue
        sdf = an.actor_sdf("p1", an.lay_out(sc, gap=True), 100.0, loop=True)
        ts = ET.fromstring(sdf).findall("actor/script/trajectory")
        one_round = sum(float(t.findall("waypoint")[-1].findtext("time")) for t in ts)
        truth_round = an.lay_out(sc, 3, gap=True).seconds / 3
        assert one_round == pytest.approx(truth_round, abs=0.01), name
        assert all(p[2] == an.HIDDEN_Z for p in poses(ts[0]) + poses(ts[-1]))


def test_people_are_light_enough_for_gazebo(fake_clips):
    """Gazebo goes through every waypoint on every step."""
    total = sum(an.actor_sdf("p", an.lay_out(sc, gap=True), 0, loop=True).count("<waypoint>")
                for sc in an.SCENARIOS.values())
    assert total < 4000
    still = an.lay_out(an.SCENARIOS["linger"])
    assert an.actor_sdf("p", still, 0).count("<waypoint>") < 10
