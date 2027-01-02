"""Flying a GPS site: getting it ready, and never leaving the line."""
import math
import random
import threading
from types import SimpleNamespace

import pytest
from pymavlink import mavutil

from kestrel_core import geometry, gps_flight, gps_maths, gps_site
from kestrel_core.behaviour.reader import BehaviourReader
from kestrel_core.behaviour.tracks import Observation
from kestrel_core.config import Config, Zone, default_behaviour
from kestrel_core.flight import Flight, FlightError, Telemetry
from kestrel_core.mission import State
from kestrel_core.safety import SafetyGate
from tests.test_mission import Rig

LAT, LON = -20.5, 28.5                          # a made-up spot
# A U: two arms with a gap between them that is OUTSIDE the fence.
U = [(0, 0), (260, 0), (260, 90), (100, 90), (100, 170), (260, 170), (260, 260), (0, 260)]


def site(shape=U, **kw):
    f = gps_maths.LocalFrame(LAT, LON)
    s = gps_site.GpsSite("U", **kw)
    for p in shape:
        s.add(gps_site.Location(*f.to_latlon(*p)))
    s.confirm()
    return s


def drone(north, east, off=(0.0, 0.0)):
    """A drone standing at (north, east) in the U, whose own metres start `off` away."""
    lat, lon = gps_maths.LocalFrame(LAT, LON).to_latlon(north, east)
    return Telemetry(lat=lat, lon=lon, north=off[0], east=off[1], t_position=1.0)


def refused(*a, **kw):
    with pytest.raises(gps_flight.SiteRefused) as e:
        gps_flight.prepare(Config(), *a, **kw)
    return str(e.value)


# ---------- getting ready ----------

@pytest.mark.parametrize("off", [(0, 0), (40, -25)])
def test_route_is_the_gap_inside_the_real_fence(off):
    cfg, frame, notes = gps_flight.prepare(Config(), site(), drone(200, 45, off))
    true = gps_maths.LocalFrame(LAT, LON)
    for p in cfg.perimeter:                     # back to GPS, then to true metres
        assert gps_maths.room(true.to_metres(*frame.to_latlon(*p)), U) > 14.5
    for pin, p in zip(site().pins, cfg.fence):
        assert frame.to_latlon(*p) == pytest.approx((pin.lat, pin.lon), abs=1e-8)
    assert math.dist(off, cfg.perimeter[0]) == min(math.dist(off, p) for p in cfg.perimeter)
    assert gps_site.HEIGHT_WARNING in notes


def test_refuses_what_it_should():
    s = site()
    s.confirmed = False
    assert "isn't confirmed" in refused(s, drone(200, 45))
    assert "outside this fence, 40 m" in refused(site(), drone(200, 130))   # in the gap of the U
    assert "km from it" in refused(site(), drone(30_000, 0))
    assert "from the fence" in refused(site(), drone(200, 3))
    crossed = site()
    crossed.pins[1], crossed.pins[6] = crossed.pins[6], crossed.pins[1]     # the file was edited by hand
    assert "cross" in refused(crossed, drone(200, 45))
    big = site([(0, 0), (9000, 0), (9000, 9000), (0, 9000)])
    assert "too far to get home" in refused(big, drone(300, 300)) and "sectors" in refused(big, drone(300, 300))


def test_zones_in_metres_from_an_old_take_off_are_left_out_and_said():
    cfg = Config(zones=[Zone("z", "restricted", [(0, 0), (5, 0), (5, 5)])])
    new, _, notes = gps_flight.prepare(cfg, site(), drone(200, 45))
    assert new.zones == [] and cfg.zones and any("left out" in n for n in notes)


def test_notices_if_the_position_shifts_before_take_off():
    _, frame, _ = gps_flight.prepare(Config(), site(), drone(200, 45))
    assert gps_flight.agrees(frame, drone(200, 45))
    assert not gps_flight.agrees(frame, drone(205, 45))


# ---------- the limits ----------

def flying_cfg():
    """The U in plain metres, with the drone's zero at its south-west corner."""
    b = default_behaviour()
    b["fences"] = [{"name": "U fence", "points": [list(p) for p in U + U[:1]]}]
    return dict(fence=U, fence_gap_m=15, perimeter=gps_maths.inset(U, 15)[0], behaviour=b, zones=[])


def test_the_gate_stops_at_the_line_not_outside_it():
    gate = SafetyGate(Config(**flying_cfg()))
    def bad(n, e): return gate.check_target(n, e, 10, investigating=False)
    assert not bad(200, 45) and not bad(200, 15)
    assert bad(200, 5) and bad(200, 130) and bad(300, 45)
    assert gate.position_ok(200, 8) and not gate.position_ok(200, 7) and not gate.position_ok(200, 130)
    assert gate.check_path((200, 45), (200, 215))               # across the gap
    assert not gate.check_path((200, 45), (50, 45))
    assert not gate.check_path((200, 4), (200, 45))             # blown close: may fly back in


def test_ways_round_never_go_near_the_fence():
    ways = SafetyGate(Config(**flying_cfg())).ways
    rng = random.Random(1)
    spots = [p for p in ((rng.uniform(0, 260), rng.uniform(0, 260)) for _ in range(300))
             if gps_maths.room(p, U) >= 12][:60]
    for a, b in zip(spots, spots[1:]):
        way = ways.find(a, b)
        assert way and way[-1] == b
        for p, q in zip([a] + way, way):
            assert gps_maths.line_room(p, q, U) >= 11.99
    assert len(ways.find((240, 45), (240, 215))) > 1
    assert ways.find((240, 45), (240, 130)) is None             # outside


# ---------- the mission ----------

@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path, **flying_cfg())
    r.flight.tel.north, r.flight.tel.east = 230, 45
    r.mission.start()
    r.flight.tel.alt = 10
    assert r.tick() == State.PATROL
    return r


def step_to_targets(r, until, most=4000):
    """Fly each leg in small steps, checking the line the whole way."""
    for _ in range(most):
        t = r.flight.target
        here = (r.flight.tel.north, r.flight.tel.east)
        far = math.dist(here, t[:2])
        k = min(1, 3 / far) if far else 1
        r.flight.tel.north += (t[0] - here[0]) * k
        r.flight.tel.east += (t[1] - here[1]) * k
        assert gps_maths.room((r.flight.tel.north, r.flight.tel.east), U) >= 11.9
        r.tick(0.5)
        if until():
            return
    raise AssertionError("never got there")


def test_a_whole_lap_stays_inside(rig):
    step_to_targets(rig, lambda: "lap 2" in rig.text())
    assert not [c for c in rig.flight.cmds if c[0] == "refused"]


def test_goes_home_round_the_corner_then_hands_over(rig):
    rig.flight.tel.north, rig.flight.tel.east = 230, 215        # the other arm
    rig.flight.tel.battery_pct = 25
    assert rig.tick() == State.RETURN_HOME
    assert ("rtl",) not in rig.flight.cmds                      # straight home crosses the gap
    step_to_targets(rig, lambda: ("rtl",) in rig.flight.cmds)
    assert gps_maths.line_room((rig.flight.tel.north, rig.flight.tel.east), (230, 45), U) >= 11.9


def test_straight_home_when_nothing_is_in_the_way(rig):
    rig.flight.tel.battery_pct = 25
    rig.tick()
    assert rig.flight.cmds[-1] == ("rtl",)


def homing(rig):
    rig.flight.tel.north, rig.flight.tel.east = 230, 215
    rig.mission._go_home("test")
    assert ("rtl",) not in rig.flight.cmds


def test_nearly_empty_battery_goes_straight_home(rig):
    homing(rig)
    rig.flight.tel.battery_pct = 10
    rig.tick()
    assert ("rtl",) in rig.flight.cmds


def test_losing_position_on_the_way_goes_straight_home(rig):
    homing(rig)
    rig.flight.live = False
    for _ in range(100):
        rig.tick()
    assert ("rtl",) in rig.flight.cmds


def test_a_person_taking_over_on_the_way_home_is_left_alone(rig):
    homing(rig)
    for _ in range(40):                 # past the moment a mode change may still be ours
        rig.tick()
    rig.flight.tel.mode = "LOITER"
    for _ in range(40):
        rig.tick()
    n = len(rig.flight.cmds)
    for _ in range(40):
        rig.tick()
    assert rig.mission.state == State.MANUAL and len(rig.flight.cmds) == n


def test_drifting_towards_the_line_turns_it_back(rig):
    rig.flight.tel.north, rig.flight.tel.east = 200, 6
    assert rig.tick() == State.RETURN_HOME and "near the fence" in rig.text()


# ---------- the autopilot's own fence ----------

class FakeAutopilot:
    """Answers like ArduPilot does, straight back into the reader."""

    def __init__(self, accept=True):
        self.params = {"FENCE_ENABLE": 0.0, "FENCE_TYPE": 7.0, "FENCE_ACTION": 1.0}
        self.points, self.accept, self.flight = [], accept, None

    def _say(self, kind, **kw):
        # From another thread, like the real reader: an answer never arrives
        # in the middle of sending the question.
        threading.Thread(target=self.flight._handle,
                         args=(SimpleNamespace(get_type=lambda: kind, **kw), 0.0)).start()

    def param_request_read_send(self, s, c, name, i):
        name = name.decode()
        self._say("PARAM_VALUE", param_id=name, param_value=self.params[name], param_type=2)

    def param_set_send(self, s, c, name, value, kind):
        self.params[name.decode()] = float(value)

    def mission_count_send(self, s, c, n, kind):
        assert kind == mavutil.mavlink.MAV_MISSION_TYPE_FENCE       # never the drone's mission
        for i in range(n):
            self._say("MISSION_REQUEST_INT", seq=i, mission_type=kind)
        self._say("MISSION_ACK", mission_type=kind, type=0 if self.accept else 4)

    def mission_item_int_send(self, s, c, seq, frame, cmd, cur, auto, count, p2, p3, p4, x, y, z, kind):
        assert cmd == mavutil.mavlink.MAV_CMD_NAV_FENCE_POLYGON_VERTEX_INCLUSION and count == len(U)
        self.points.append((x / 1e7, y / 1e7))


def linked(pilot, new_link=True):
    f = Flight("tcp:x:1", SafetyGate(Config()), log=lambda m: None)
    f.m = SimpleNamespace(mav=pilot, target_system=1, target_component=1, mavlink20=lambda: new_link)
    pilot.flight = f
    return f


def test_fence_is_loaded_and_settings_put_back():
    pilot = FakeAutopilot()
    f, pins = linked(pilot), [(p.lat, p.lon) for p in site().pins]
    f.load_fence(pins)
    assert sorted(pilot.points) == [pytest.approx(p, abs=1e-7) for p in sorted(pins)]
    assert pilot.params == {"FENCE_ENABLE": 1, "FENCE_TYPE": 4, "FENCE_ACTION": 1}
    f.put_fence_settings_back()
    assert pilot.params == {"FENCE_ENABLE": 0, "FENCE_TYPE": 7, "FENCE_ACTION": 1}


def test_no_flight_without_the_backup_fence():
    with pytest.raises(FlightError, match="didn't accept"):
        linked(FakeAutopilot(accept=False)).load_fence([(0, 0)] * len(U))
    with pytest.raises(FlightError, match="too old"):
        linked(FakeAutopilot(), new_link=False).load_fence([(0, 0)] * len(U))


# ---------- crossing the fence ----------

def walk(path, error=1.0, cfg=None):
    said = []
    r = BehaviourReader(cfg or Config(**flying_cfg()), say=lambda t: None, minute_of_day=lambda: 23 * 60)
    for i, p in enumerate(path):
        said += r.observe(i / 5, [Observation(i / 5, 1, p, error)])
    return said


def test_crossing_the_line_is_an_alert():
    said = walk([(200, 12 - i * 0.2) for i in range(120)])      # walks out over the west side
    assert len([s for s in said if "crossed the U fence, heading west" in s]) == 1
    assert said[0].startswith("ALERT")


@pytest.mark.parametrize("path,error", [
    ([(100 + i * 0.25, 1 + math.sin(i)) for i in range(200)], 1.0),         # beside the line, wobbling over it
    ([(200, 12 - i * 0.2 if i < 55 else 1 + (i - 55) * 0.2) for i in range(110)], 1.0),    # up to it and back
    ([(200, 12 - i * 0.2) for i in range(120)], 20.0),                      # too vague to say
])
def test_not_a_crossing(path, error):
    assert not [s for s in walk(path, error) if "crossed" in s]


def test_picking_a_site_in_the_questions(tmp_path):
    from kestrel_core import wizard
    folder = tmp_path / "sites"
    gps_site.save(site(), str(folder / "U.yaml"))
    draft = site()
    draft.confirmed, draft.name = False, "Draft"
    gps_site.save(draft, str(folder / "Draft.yaml"))
    answers, out = iter(["", "1"] + [""] * 20), []
    cfg = wizard.setup(str(tmp_path / "c.yaml"), ask=lambda q: next(answers), out=out.append, sites=str(folder))
    assert cfg.site_file == str(folder / "U.yaml")
    assert any("'Draft' isn't confirmed" in str(o) for o in out)


def test_goes_the_other_way_when_someone_is_near_a_corner():
    """A ring-shaped choice: an L with the short way round its inner corner."""
    ell = [(0, 0), (120, 0), (120, 60), (65, 60), (65, 120), (0, 120)]
    cfg = Config(fence=ell, fence_gap_m=15, perimeter=gps_maths.inset(ell, 15)[0], zones=[])
    ways = SafetyGate(cfg).ways
    a, b = (105, 45), (50, 105)
    short = ways.find(a, b)
    person = short[0]
    other = ways.find(a, b, [person], 15)
    assert len(short) > 1 and other and other[-1] == b
    assert all(math.dist(p, person) >= 15 for p in other[:-1])
    for p, q in zip([a] + other, other):
        assert gps_maths.line_room(p, q, ell) >= 11.99
