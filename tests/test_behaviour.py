"""The behaviour reader, on made-up walks (sim/paths.py): no camera, no drone."""
import dataclasses
import os
import sys
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sim"))

import paths  # noqa: E402
from kestrel_core import config  # noqa: E402
from kestrel_core.behaviour import explain, measure, recognise, records, score  # noqa: E402
from kestrel_core.behaviour.reader import BehaviourReader  # noqa: E402
from kestrel_core.behaviour.tracks import Observation, PersonTrack  # noqa: E402
from kestrel_core.flight import Telemetry  # noqa: E402
from kestrel_core.perception import Detection, FrameReport  # noqa: E402

REPORTED = [n for n, w in paths.WALKS.items() if w.expect]
NORMAL = [n for n, w in paths.WALKS.items() if not w.expect]


# ---------- the rule as a whole ----------

@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("name", REPORTED)
def test_reports_what_it_should(name, seed):
    alerts = paths.play(paths.WALKS[name], seed)
    assert alerts and alerts[-1].startswith(paths.WALKS[name].expect + ":")


@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("name", NORMAL)
def test_stays_quiet_when_it_should(name, seed):
    assert paths.play(paths.WALKS[name], seed) == []


def test_the_sentence_is_the_agreed_one():
    assert paths.play(paths.WALKS["stands at night"])[-1] == (
        "CHECK: one person has stayed within 5 m of the north fence for 3 minutes, "
        "outside working hours. Confidence: high.")


def test_each_level_is_reported_once():
    got = [a.split(":")[0] for a in paths.play(paths.WALKS["very long"])]
    assert got == ["WATCH", "CHECK", "ALERT"]


def test_nothing_before_the_first_limit():
    w = dataclasses.replace(paths.WALKS["restricted"], minutes=59 / 60)
    assert paths.play(w) == []


def test_hanging_around_the_5_m_line_does_not_repeat_alerts():
    for seed in range(5):
        w = dataclasses.replace(paths.WALKS["stands at night"], where=lambda t: (35, 0), minutes=10)
        assert len(paths.play(w, seed)) <= 3


def test_time_out_of_view_is_not_counted_and_is_admitted():
    """In view 20 s, out 10 s, over and over: 6 minutes there, 4 watched."""
    w = dataclasses.replace(paths.WALKS["stands at night"], minutes=6,
                            where=lambda t: (38, 0) if t % 30 < 20 else None)
    alerts = paths.play(w)
    assert [a.split(":")[0] for a in alerts] == ["WATCH", "CHECK"]      # not again after each gap
    last = alerts[-1]
    assert last.startswith("CHECK: one person was seen within 5 m")
    assert "3 minutes in total, over 4 minutes" in last
    assert "Confidence: medium (not in view the whole time)" in last


def test_new_tracker_number_starts_from_zero():
    """Two numbers might be two people, so their times are never added up."""
    r = BehaviourReader(paths.site(), say=lambda t: None, minute_of_day=lambda: paths.NIGHT)
    for i in range(110 * 5):
        assert r.observe(i / 5, [Observation(i / 5, 1 if i < 55 * 5 else 2, (38, 0))]) == []


# ---------- measuring ----------

def test_fence_distance_and_position_along_it():
    line = [(0, 0), (0, 10), (10, 10)]
    assert measure.on_fence((-3, 4), line) == pytest.approx((3, 4))
    assert measure.on_fence((5, 12), line) == pytest.approx((2, 15))


def test_far_away_or_turning_makes_positions_less_certain():
    near, far = measure.ground_error(10, 10), measure.ground_error(40, 10)
    assert near < 2 < 5 < far
    assert measure.ground_error(10, 10, 60) > near
    assert measure.ground_error(10, 0) == float("inf")


def test_one_wild_frame_is_ignored():
    track = PersonTrack(1, 60)
    for i, n in enumerate((38, 38, 99, 38)):
        track.add(Observation(i / 10, 1, (n, 0)))
    assert track.add(Observation(0.6, 1, (38, 0))).north == 38


# ---------- scoring and explaining ----------

def behaviour(**kw):
    return recognise.Behaviour(recognise.NEAR_FENCE, "north fence",
                               **{"watched_s": 200, "span_s": 200, "position": (38, 0), **kw})


def test_every_point_has_a_written_reason():
    s = score.score(behaviour(position=(38, 60)), paths.site(), paths.NIGHT)
    assert (s.level, s.points, len(s.why)) == ("ALERT", 4, 3)


def test_work_area_is_only_normal_in_working_hours():
    there = behaviour(position=(38, -45))
    assert score.score(there, paths.site(), paths.NOON).level is None
    assert score.score(there, paths.site(), paths.NIGHT).level == "CHECK"


def test_durations_round_down():
    assert [explain.duration(s) for s in (60.9, 119, 179, 180)] == [
        "60 seconds", "119 seconds", "2 minutes", "3 minutes"]


def test_rules_are_given_nothing_about_looks_or_identity():
    assert {f.name for f in dataclasses.fields(Observation)} == {"t", "person", "ground", "error_m", "detector"}


# ---------- from live camera reports ----------

def report(t, ground=(38, 0), box=(300, 200, 320, 260), heading=0.0, real=0.0):
    pose = Telemetry(north=25, east=0, alt=10, heading_deg=heading, t_boot=t)
    return FrameReport(real, [Detection(7, box, 0.8, ground)], np.zeros((480, 640, 3), np.uint8), pose=pose)


def live(tmp_path, reports, cfg=None):
    said = []
    reader = BehaviourReader(cfg or paths.site(), records.Records(str(tmp_path), 30), said.append,
                             lambda: paths.NIGHT)
    for r in reports:
        reader.process([r])
    return reader, said


def test_live_reports_use_the_drones_clock(tmp_path):
    """200 simulator seconds that took 1000 real ones count as 200."""
    reader, _ = live(tmp_path, [report(i / 5, real=i) for i in range(1000)])
    alerts = records.read(reader.records.alerts_path)
    assert [a["level"] for a in alerts] == ["WATCH", "CHECK"]
    assert alerts[-1]["watched_s"] == pytest.approx(180, abs=2)


@pytest.mark.parametrize("box", [(300, 200, 310, 220), (300, 420, 340, 480)])
def test_too_small_or_cut_off_says_cant_tell_once(tmp_path, box):
    reader, said = live(tmp_path, [report(i / 5, box=box) for i in range(1000)])
    assert records.read(reader.records.alerts_path) == []
    assert len(said) == 1 and "can't tell" in said[0]


def test_drone_restart_clears_everyone(tmp_path):
    times = [i / 5 for i in range(250)] + [i / 5 for i in range(250)]       # 50 s, twice
    reader, said = live(tmp_path, [report(t) for t in times])
    assert said == [] and not reader.broken


def test_a_fault_never_reaches_the_flight(tmp_path):
    reader, said = live(tmp_path, [SimpleNamespace(pose=Telemetry(t_boot=1.0), detections=None)] * 3)
    assert reader.broken and len(said) == 1 and "flight is not affected" in said[0]


def test_without_a_fence_staying_is_never_reported_but_running_is(tmp_path):
    reader, said = live(tmp_path, [report(i / 5) for i in range(1000)], config.Config())
    assert not said and not reader.worth_watching()
    _, said = live(tmp_path, [report(i / 5, ground=(0, i * 0.8)) for i in range(40)], config.Config())
    assert len(said) == 1 and "ran east" in said[0]


# ---------- running ----------

def test_running_sentence():
    assert paths.play(paths.WALKS["runs at fence"])[-1] == (
        "ALERT: one person ran towards the north fence at about 4 m/s for 3 seconds, "
        "outside working hours. Confidence: high.")


def test_running_with_vague_positions_is_not_guessed():
    w = dataclasses.replace(paths.WALKS["runs at fence"], error_m=5)
    assert paths.play(w) == []
    w = dataclasses.replace(paths.WALKS["runs at fence"], error_m=3)
    assert "Confidence: medium (position only known to about 3 m)" in paths.play(w)[-1]


def test_shift_change_does_not_excuse_running_in_a_restricted_zone():
    b = recognise.Behaviour(recognise.RUNNING, position=(35, 60), watched_s=4, speed_mps=4)
    assert score.score(b, paths.site(), paths.SHIFT).level
    b.position = (5, 0)
    assert score.score(b, paths.site(), paths.SHIFT).level is None


# ---------- asking the drone to keep looking ----------

def test_asks_for_a_longer_look_only_where_it_matters():
    for place, clock, wanted in (((38, 0), paths.NIGHT, {1}), ((28, 0), paths.NIGHT, set()),
                                 ((38, -45), paths.NOON, set())):       # work area
        r = BehaviourReader(paths.site(), say=lambda t: None, minute_of_day=lambda: clock)
        for i in range(50):
            r.observe(i / 5, [Observation(i / 5, 1, place)])
        assert r.worth_watching() == wanted


# ---------- records ----------

def test_old_tracking_is_deleted_but_alerts_and_other_files_are_kept(tmp_path):
    day = 86400
    now = [1_800_000_000.0]
    rec = records.Records(str(tmp_path), 30, now=lambda: now[0])
    point = PersonTrack(1, 60)
    point.add(Observation(0, 1, (1, 2)))
    p = point.add(Observation(1, 1, (1, 2)))
    rec.track(1, p)
    rec.alert({"person": 1, "text": "x"})
    (tmp_path / "tracks" / "notes.txt").write_text("mine")
    now[0] += 29 * day
    rec.track(1, p)
    assert len(os.listdir(rec.tracks_dir)) == 3
    now[0] += 3 * day
    BehaviourReader(paths.site(), rec)                  # just starting up is enough
    assert len(os.listdir(rec.tracks_dir)) == 2 and (tmp_path / "tracks" / "notes.txt").exists()
    assert len(records.read(rec.alerts_path)) == 1


def test_reviews_say_who_and_keep_every_answer(tmp_path):
    rec = records.Records(str(tmp_path), 30)
    a = rec.alert({"person": 1, "text": "x"})
    rec.review(a, "Guard A", "false")
    rec.review(a, "Guard B", "real")
    assert [r["by"] for r in records.read(rec.reviews_path)] == ["Guard A", "Guard B"]
    for bad in ((a, " ", "real"), (a, "Guard A", "maybe"), ("nope", "Guard A", "real")):
        with pytest.raises(ValueError):
            rec.review(*bad)


# ---------- settings ----------

@pytest.mark.parametrize("change,problem", [
    ({"keep_days": 0}, "keep_days"),
    ({"near_fence": {"first_s": 1}}, "first_s"),            # a glimpse can't raise an alert
    ({"near_fence": {"first_s": 200}}, "must go up"),
    ({"levels": {"watch": 5}}, "must go up"),
    ({"fences": [{"name": "a", "points": [[1, 1]]}]}, "at least 2"),
    ({"fences": [{"name": "a", "points": [[1, 1], [1, 1]]}]}, "repeated"),
    ({"gates": [{"name": "g", "position": [1, 1]}]}, "radius_m"),
    ({"points": {"no_ppe": 2}}, "unknown setting"),         # clothing can't be scored
])
def test_bad_settings_are_refused(change, problem):
    with pytest.raises(config.ConfigError, match=problem):
        config.from_dict({"behaviour": change})


def test_settings_survive_saving(tmp_path):
    path = str(tmp_path / "c.yaml")
    config.save(paths.site(), path)
    assert config.load(path).behaviour == paths.site().behaviour


def test_simulator_settings_have_the_north_fence():
    cfg = config.load(os.path.join(ROOT, "sim", "kestrel_sim.yaml"))
    assert cfg.behaviour["fences"][0]["name"] == "north fence"


def test_drone_clock_comes_from_its_position_messages():
    from kestrel_core.flight import Flight
    f = Flight("tcp:none", None, log=lambda m: None)
    f._handle(SimpleNamespace(get_type=lambda: "LOCAL_POSITION_NED", x=1.0, y=2.0, time_boot_ms=61500), 5.0)
    assert f.telemetry().t_boot == 61.5


def test_alert_saves_the_picture_it_was_made_from(tmp_path):
    taken = []
    def photo(frame, person, level, box):
        taken.append((frame, person, level, box))
        return f"snapshots/{level}.jpg"
    reader = BehaviourReader(paths.site(), records.Records(str(tmp_path), 30), lambda t: None,
                             lambda: paths.NIGHT, photo=photo)
    for i in range(1000):
        r = report(i / 5)
        reader.process([r])
        if taken and len(taken) == 1 and taken[0][0] is not None:
            assert taken[0][0] is r.frame
            taken[0] = (None, *taken[0][1:])
    assert [t[1:] for t in taken] == [(7, "WATCH", (300, 200, 320, 260)), (7, "CHECK", (300, 200, 320, 260))]
    saved = records.read(reader.records.alerts_path)
    assert [a["photo"] for a in saved] == ["snapshots/WATCH.jpg", "snapshots/CHECK.jpg"]
