"""Scoring tests with fake sightings: no camera, no YOLO, no simulator."""
import pytest

from kestrel_core.assessment import PPE, Assessor, Sighting, TrackHistory
from kestrel_core.config import Config, Zone

PERIMETER = [(0, 0), (100, 0), (100, 100), (0, 100)]
WORK = Zone("pit", "work_area", [(10, 10), (40, 10), (40, 40), (10, 40)])
RESTRICTED = Zone("explosives store", "restricted", [(60, 60), (90, 60), (90, 90), (60, 90)])
BUFFER = Zone("north fence strip", "fence_buffer", [(90, 0), (100, 0), (100, 100), (90, 100)])

NOON = 12 * 60
MIDNIGHT = 0


def cfg(**kw):
    return Config(perimeter=PERIMETER, zones=[WORK, RESTRICTED, BUFFER], **kw)


def track(points, ppe=PPE(), dt=1.0):
    """A track that visited `points` one per `dt` seconds."""
    h = TrackHistory(1)
    for i, p in enumerate(points):
        h.add(Sighting(t=i * dt, ground=p, ppe=ppe))
    return h


def weight_of(a, word):
    return [r for r in a.reasons if word in r]


def test_worker_in_work_zone_in_hours_with_ppe_is_low():
    a = Assessor(cfg()).assess(track([(20, 20)] * 5, PPE(True, True)), NOON)
    assert a.level == "LOW"
    assert weight_of(a, "wearing hard hat and hi-vis vest")
    assert weight_of(a, "inside work area 'pit'")


def test_restricted_zone_at_night_without_ppe_is_high():
    a = Assessor(cfg()).assess(track([(70, 70)] * 5, PPE(False, False)), MIDNIGHT)
    assert a.level == "HIGH"
    for word in ("restricted zone 'explosives store'", "no hard hat", "outside working hours", "night"):
        assert weight_of(a, word), word
    # 4 restricted + 2 no PPE + 2 outside hours + 2 night
    assert a.score == 10


def test_ppe_unknown_is_neutral_and_says_why():
    a = Assessor(cfg()).assess(track([(50, 50)] * 3), NOON)
    assert weight_of(a, "+0 PPE unknown (no PPE model loaded)")


def test_ppe_vote_smooths_flicker():
    h = TrackHistory(1)
    for i, hat in enumerate([True, True, False, True, True]):
        h.add(Sighting(i, (5, 5), PPE(hard_hat=hat)))
    assert h.ppe().hard_hat is True
    assert h.ppe().vest is None


def test_loitering_detected_after_configured_time():
    c = cfg()
    still = track([(50, 50 + 0.5 * (i % 2)) for i in range(70)])   # wobbles within 1 m for 69 s
    a = Assessor(c).assess(still, NOON)
    assert weight_of(a, "stayed within 5 m")
    short = track([(50, 50)] * 30)
    assert not weight_of(Assessor(c).assess(short, NOON), "stayed within")


def test_running_detected_walking_not():
    runner = track([(50, 20 + 4 * i) for i in range(5)])   # 4 m/s
    walker = track([(50, 20 + 1 * i) for i in range(5)])   # 1 m/s
    assert weight_of(Assessor(cfg()).assess(runner, NOON), "moving fast")
    assert not weight_of(Assessor(cfg()).assess(walker, NOON), "moving fast")


def test_speed_needs_enough_history():
    assert track([(0, 0), (0, 10)]).speed(2.0) is None


def test_approaching_fence_from_outside():
    # Outside the north fence (north > 100) walking south towards it.
    approaching = track([(130 - i, 50) for i in range(8)])
    leaving = track([(110 + i, 50) for i in range(8)])
    inside = track([(80 - i, 50) for i in range(8)])
    assert weight_of(Assessor(cfg()).assess(approaching, NOON), "closer to the fence")
    assert not weight_of(Assessor(cfg()).assess(leaving, NOON), "closer to the fence")
    assert not weight_of(Assessor(cfg()).assess(inside, NOON), "closer to the fence")


def test_unknown_position_skips_zone_rules():
    h = TrackHistory(1)
    h.add(Sighting(0, None))
    a = Assessor(cfg()).assess(h, NOON)
    assert weight_of(a, "ground position unknown")


def test_weights_and_thresholds_come_from_config():
    c = cfg()
    c.assessment["weights"]["in_fence_buffer"] = 10
    a = Assessor(c).assess(track([(95, 50)] * 3), NOON)
    assert a.level == "HIGH"
    assert weight_of(a, "+10 inside fence buffer")


def test_explain_is_readable():
    a = Assessor(cfg()).assess(track([(70, 70)] * 3), NOON)
    text = a.explain()
    assert text.startswith(a.level)
    assert "restricted zone" in text
