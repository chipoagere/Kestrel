"""
State machine tests with a fake drone, a fake clock and fake detections.
The fake drone uses the real SafetyGate, so these also prove that the
mission can't get an unsafe command past it.
"""
import copy
import math

import pytest

from kestrel_core.alerts import Alerts
from kestrel_core.assessment import Assessor
from kestrel_core.config import Config, Zone
from kestrel_core.flight import Telemetry
from kestrel_core.mission import Mission, State
from kestrel_core.perception import Detection, FrameReport
from kestrel_core.safety import SafetyGate

# Starts away from home so the drone isn't already at waypoint 1 after take-off.
PERIMETER = [(100, 0), (100, 100), (0, 100), (0, 0)]
RESTRICTED = Zone("store", "restricted", [(60, 60), (90, 60), (90, 90), (60, 90)])
WORK = Zone("pit", "work_area", [(10, 10), (40, 10), (40, 40), (10, 40)])
NOON = 12 * 60


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeFlight:
    """Teleports to targets on arrive(); records every command."""

    def __init__(self, cfg, clock):
        self.gate = SafetyGate(cfg)
        self.clock = clock
        self.tel = Telemetry(armed=True, mode="GUIDED", battery_pct=90, lat=-20.0, lon=30.0)
        self.target = None
        self.cmds = []
        self.live = True   # set False to simulate telemetry stopping

    def telemetry(self):
        if self.live:
            self.tel.t_position = self.tel.t_battery = self.clock()
        return copy.copy(self.tel)

    def takeoff(self, alt):
        self.cmds.append(("takeoff", alt))
        self.target = (0, 0, alt)
        return True

    def goto(self, n, e, alt, *, yaw_deg=None, investigating=False, people=()):
        if self.gate.check_target(n, e, alt, investigating=investigating, people=people):
            self.cmds.append(("refused", n, e, alt))
            return False
        self.cmds.append(("goto", n, e, alt, investigating, tuple(people)))
        self.target = (n, e, alt)
        return True

    def turn(self, deg, rate):
        self.cmds.append(("turn", deg))

    def point_gimbal(self, pitch):
        self.cmds.append(("gimbal", pitch))

    def rtl(self):
        self.cmds.append(("rtl",))
        self.tel.mode = "RTL"

    def land(self):
        self.cmds.append(("land",))

    def arrive(self):
        self.tel.north, self.tel.east, self.tel.alt = self.target

    def gotos(self):
        return [c for c in self.cmds if c[0] == "goto"]


class Rig:
    def __init__(self, tmp_path, **cfg_kw):
        cfg_kw.setdefault("perimeter", PERIMETER)
        cfg_kw.setdefault("zones", [RESTRICTED, WORK])
        self.cfg = Config(**cfg_kw)
        self.clock = Clock()
        self.flight = FakeFlight(self.cfg, self.clock)
        self.out = []
        self.alerts = Alerts(str(tmp_path / "intrusions.log"), str(tmp_path / "snaps"), self.out.append)
        self.ai_ok = True
        self.mission = Mission(self.cfg, self.flight, Assessor(self.cfg), self.alerts,
                               perception_ok=lambda now: self.ai_ok, clock=self.clock,
                               minute_of_day=lambda: NOON)

    def tick(self, dt=0.1, people=None):
        """Advance time; people = {track_id: (north, east)} seen this frame."""
        self.clock.t += dt
        reports = []
        if people is not None:
            dets = [Detection(tid, (0, 0, 10, 20), 0.9, pos)
                    for tid, pos in people.items()]
            reports.append(FrameReport(self.clock.t, dets, None))
        return self.mission.tick(reports)

    def airborne(self):
        self.mission.start()
        self.flight.arrive()
        assert self.tick() == State.PATROL

    def text(self):
        return "\n".join(self.out)


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


def test_takeoff_then_patrol_to_first_corner(rig):
    rig.mission.start()
    assert rig.tick() == State.TAKEOFF          # still on the ground
    rig.flight.arrive()
    assert rig.tick() == State.PATROL
    assert rig.flight.gotos()[-1][1:4] == (100, 0, 10)


def test_scan_turns_four_times_without_blocking_then_next_corner(rig):
    rig.airborne()
    rig.flight.arrive()
    assert rig.tick() == State.SCAN
    turns = 0
    for _ in range(200):                         # 20 s of ticks
        rig.tick()
        turns = sum(1 for c in rig.flight.cmds if c[0] == "turn")
        if rig.mission.state == State.PATROL:
            break
    assert turns == 4
    assert rig.flight.gotos()[-1][1:3] == (100, 100)


def test_battery_low_mid_scan_returns_home(rig):
    rig.airborne()
    rig.flight.arrive()
    rig.tick()
    assert rig.mission.state == State.SCAN
    rig.flight.tel.battery_pct = 29
    assert rig.tick() == State.RETURN_HOME
    assert ("rtl",) in rig.flight.cmds


def see(rig, people, frames=6, dt=0.2):
    for _ in range(frames):
        rig.tick(dt, people)


def test_suspicious_person_full_cycle(rig):
    rig.airborne()
    rig.flight.tel.north, rig.flight.tel.east = 30, 50   # partway along the route
    see(rig, {7: (75, 75)})                              # in the restricted zone
    assert rig.mission.state == State.OBSERVE
    assert "PATROL -> INVESTIGATE" in rig.text()
    # +4 restricted, -1 working hours = 3 = MEDIUM
    assert "ALERT MEDIUM" in rig.text() and "restricted zone 'store'" in rig.text()

    goto = rig.flight.gotos()[-1]
    assert goto[4] is True                               # investigating flag
    assert goto[1:3] == (30, 50)                         # hovers where it was
    assert goto[3] >= rig.cfg.min_investigate_alt_m

    rig.flight.arrive()
    rig.tick(0.2, {7: (75, 75)})
    assert rig.mission.state == State.OBSERVE
    gimbal = [c for c in rig.flight.cmds if c[0] == "gimbal"][-1][1]
    assert gimbal < 0                                    # looking down at them

    t_end = rig.clock.t + rig.cfg.observe_seconds
    while rig.clock.t < t_end + 0.5:
        rig.tick(0.5, {7: (75, 75)})
    # It never left its route, so it's straight back to patrolling.
    assert "OBSERVE -> RESUME" in rig.text()
    assert rig.mission.state == State.PATROL
    assert rig.flight.gotos()[-1][1:3] == (100, 0)       # same corner as before


def test_same_person_not_investigated_again_straight_away(rig):
    rig.airborne()
    see(rig, {7: (75, 75)})
    rig.mission._enter(State.RESUME)
    rig.flight.arrive()
    rig.tick()
    assert rig.mission.state == State.PATROL
    see(rig, {7: (75, 75)})
    assert rig.mission.state == State.PATROL
    see(rig, {8: (76, 75)})                              # new ID, same place
    assert rig.mission.state == State.PATROL


def test_worker_in_work_zone_is_not_investigated(rig):
    rig.airborne()
    for _ in range(6):
        rig.clock.t += 0.2
        det = Detection(3, (0, 0, 10, 20), 0.9, (20, 20))
        rig.mission.tick([FrameReport(rig.clock.t, [det], None)])
    assert rig.mission.state == State.PATROL
    assert "person #3 seen: LOW" in rig.text()
    assert "ALERT" not in rig.text()


def test_gives_up_when_person_lost(rig):
    rig.airborne()
    see(rig, {7: (75, 75)})
    assert rig.mission.state == State.OBSERVE
    for _ in range(int(rig.cfg.lost_timeout_s / 0.5) + 2):
        rig.tick(0.5)                                    # nobody in view
    assert rig.mission.state in (State.RESUME, State.PATROL)
    assert "lost sight of person #7" in rig.text()


def test_person_walking_at_drone_keeps_standoff(rig):
    rig.airborne()
    see(rig, {7: (75, 75)})
    rig.flight.arrive()
    rig.tick(0.2, {7: (75, 75)})
    assert rig.mission.state == State.OBSERVE
    drone = (rig.flight.tel.north, rig.flight.tel.east)
    # They walk straight at the drone, 1 m per step.
    pos = (75.0, 75.0)
    for _ in range(12):
        d = math.dist(pos, drone)
        pos = (pos[0] + (drone[0] - pos[0]) / d, pos[1] + (drone[1] - pos[1]) / d)
        rig.tick(0.5, {7: pos})
        rig.flight.arrive()
        drone = (rig.flight.tel.north, rig.flight.tel.east)
        assert math.dist(drone, pos) >= rig.cfg.standoff_m - 1.0   # at most one step of lag
    for g in rig.flight.gotos():
        if g[4]:
            assert all(math.dist(g[1:3], p) >= rig.cfg.standoff_m for p in g[5])


def test_ai_dies_during_patrol_keeps_patrolling(rig):
    rig.airborne()
    rig.ai_ok = False
    rig.clock.t += 40                                    # past start-up grace
    rig.tick()
    assert rig.mission.state == State.PATROL
    rig.flight.arrive()
    rig.tick()
    assert rig.mission.state == State.SCAN               # still doing its rounds
    assert "patrolling without detection" in rig.text()


def test_ai_dies_during_investigation_resumes_patrol(rig):
    rig.airborne()
    see(rig, {7: (75, 75)})
    rig.ai_ok = False
    assert rig.tick() == State.RESUME


def test_geofence_breach_returns_home(rig):
    rig.airborne()
    rig.flight.tel.north = 150                           # blown 50 m outside
    assert rig.tick() == State.RETURN_HOME


def test_telemetry_loss_returns_home(rig):
    rig.airborne()
    rig.flight.live = False
    for _ in range(60):
        rig.tick()
    assert rig.mission.state == State.RETURN_HOME


def test_battery_overrides_investigation(rig):
    rig.airborne()
    see(rig, {7: (75, 75)})
    rig.flight.arrive()
    rig.tick(0.2, {7: (75, 75)})
    assert rig.mission.state == State.OBSERVE
    rig.flight.tel.battery_pct = 20
    assert rig.tick(0.2, {7: (75, 75)}) == State.RETURN_HOME
    see(rig, {9: (70, 70)})                              # nothing pulls it back
    assert rig.mission.state == State.RETURN_HOME
    rig.flight.tel.armed = False
    rig.tick(3)
    assert rig.mission.state == State.LANDED


def test_rtl_not_accepted_falls_back_to_land(rig):
    rig.airborne()
    rig.flight.rtl = lambda: rig.flight.cmds.append(("rtl",))   # mode never changes
    rig.flight.tel.battery_pct = 10
    for _ in range(150):
        rig.tick()
    assert ("land",) in rig.flight.cmds


def test_operator_mode_change_hands_over(rig):
    rig.airborne()
    rig.flight.tel.mode = "LOITER"
    for _ in range(30):
        rig.tick()
    assert rig.mission.state == State.MANUAL
    n = len(rig.flight.cmds)
    see(rig, {7: (75, 75)})
    assert len(rig.flight.cmds) == n                     # no commands while a human flies
    rig.flight.tel.mode = "GUIDED"
    assert rig.tick() == State.RESUME


def test_no_safe_watch_point_resumes(tmp_path):
    # Too close to someone in a corner of the site: backing off would leave the geofence.
    r = Rig(tmp_path, perimeter=[(0, 0), (60, 0), (60, 60), (0, 60)], geofence_margin_m=2, zones=[])
    r.cfg.assessment["weights"]["during_working_hours"] = 5                 # make them MEDIUM
    r.airborne()
    see(r, {7: (8, 8)})
    assert r.mission.state in (State.RESUME, State.PATROL, State.SCAN)   # back on its route
    assert "no safe place to watch" in r.text()


def test_alert_lines_are_logged_with_human_note(rig, tmp_path):
    rig.airborne()
    see(rig, {7: (75, 75)})
    log = (tmp_path / "intrusions.log").read_text()
    assert "ALERT MEDIUM | person #7" in log
    assert "For human review" in log
    assert "lat " in log


def last_gimbal(rig):
    return [c for c in rig.flight.cmds if c[0] == "gimbal"][-1][1]


def test_gimbal_set_to_config_pitch_after_takeoff(tmp_path):
    rig = Rig(tmp_path, gimbal_pitch_deg=-60.0)
    rig.airborne()
    assert last_gimbal(rig) == -60.0


def test_gimbal_reset_after_scan(rig):
    rig.airborne()
    rig.flight.arrive()
    assert rig.tick() == State.SCAN
    rig.flight.cmds.append(("gimbal", 0.0))              # something moved it mid-scan
    for _ in range(200):
        if rig.tick() == State.PATROL:
            break
    assert last_gimbal(rig) == rig.cfg.gimbal_pitch_deg == -45.0


def test_gimbal_reset_after_investigate(rig):
    rig.airborne()
    see(rig, {7: (75, 75)})
    assert rig.mission.state == State.OBSERVE
    assert last_gimbal(rig) != rig.cfg.gimbal_pitch_deg  # aimed at the person
    for _ in range(int(rig.cfg.lost_timeout_s / 0.5) + 2):
        rig.tick(0.5)
    assert rig.mission.state in (State.RESUME, State.PATROL)
    assert last_gimbal(rig) == rig.cfg.gimbal_pitch_deg


# ---------- every box rated, every alert photographed ----------

def test_people_are_rated_from_their_first_frame_but_not_acted_on(rig):
    rig.airborne()
    rig.tick(0.2, {7: (75, 75)})                         # one frame, restricted zone
    assert rig.mission.assessments[7].level == "MEDIUM"  # the box on screen has a level
    assert "ALERT" not in rig.text()                     # ...but no alert yet
    assert rig.mission.state == State.PATROL             # ...and no flying towards it
    see(rig, {7: (75, 75)}, frames=rig.cfg.detection["confirm_frames"])
    assert "ALERT MEDIUM" in rig.text() and rig.mission.state == State.OBSERVE


def test_alert_photo_is_the_frame_the_person_was_in(rig, tmp_path):
    import numpy as np
    rig.airborne()
    frame_with_7 = np.full((24, 32, 3), 50, dtype=np.uint8)
    frame_without_7 = np.full((24, 32, 3), 200, dtype=np.uint8)
    sent = []
    real_alert = rig.alerts.alert
    rig.alerts.alert = lambda tid, a, where, frame=None, box=None, note="", frame_no=None: (
        sent.append((tid, frame)), real_alert(tid, a, where, frame, box, note, frame_no))[1]

    def frame(people, img):
        rig.clock.t += 0.2
        dets = [Detection(t, (2, 2, 10, 20), 0.9, pos) for t, pos in people.items()]
        rig.mission.tick([FrameReport(rig.clock.t, dets, img)])

    for _ in range(4):                    # open ground at noon: LOW, no alert
        frame({7: (50, 5)}, frame_with_7)
    assert sent == []
    rig.mission.minute_of_day = lambda: 23 * 60          # night falls: now MEDIUM
    frame({8: (5, 50)}, frame_without_7)                  # this frame shows only #8
    tid, img = next(x for x in sent if x[0] == 7)
    assert img is frame_with_7                            # #7's photo shows #7
    assert any(p.name.endswith("_person7_MEDIUM.jpg") for p in (tmp_path / "snaps").iterdir())


def test_evidence_forgotten_with_the_track(rig):
    import numpy as np
    rig.airborne()
    rig.mission.tick([FrameReport(rig.clock.t, [Detection(9, (0, 0, 5, 5), 0.9, (50, 5))],
                                  np.zeros((4, 4, 3), dtype=np.uint8))])
    assert 9 in rig.mission.evidence
    rig.clock.t += 120
    rig.tick()
    assert 9 not in rig.mission.evidence


# ---------- what reports need: frame numbers and later positions ----------

def test_alert_lines_carry_the_frame_number(rig, tmp_path):
    rig.airborne()
    for i in range(6):
        rig.clock.t += 0.2
        det = Detection(7, (0, 0, 10, 20), 0.9, (75, 75))
        rig.mission.tick([FrameReport(rig.clock.t, [det], None, seq=100 + i)])
    log = (tmp_path / "intrusions.log").read_text()
    assert "ALERT MEDIUM | person #7" in log
    line = next(l for l in log.splitlines() if "ALERT MEDIUM" in l)
    assert "| frame 10" in line                       # the frame #7 was last seen in (100-105)


def test_alerted_people_get_a_position_every_few_seconds(rig, tmp_path):
    from kestrel_core import mission as mission_mod
    rig.airborne()
    rig.mission._enter = lambda state: None           # stay put: only the logging matters here
    see(rig, {7: (75, 75)})                           # alerted
    t_end = rig.clock.t + 3 * mission_mod.SEEN_EVERY_S + 0.5
    while rig.clock.t < t_end:
        rig.tick(0.5, {7: (75, 75)})
    seen = [l for l in (tmp_path / "intrusions.log").read_text().splitlines() if "| SEEN |" in l]
    assert len(seen) == 3 and "person #7 | approx 75 m N, 75 m E" in seen[0]


def test_low_people_get_no_position_lines(rig, tmp_path):
    rig.airborne()
    for _ in range(80):
        rig.tick(0.5, {4: (50, 5)})                   # open ground at noon: LOW
    log = tmp_path / "intrusions.log"
    assert not log.exists() or "SEEN" not in log.read_text()


# ---------- hover and watch ----------

def watching(rig, person=(75, 75), wanted=()):
    rig.mission.worth_watching = lambda: set(wanted)
    rig.airborne()
    rig.flight.tel.north, rig.flight.tel.east = 50, 60
    rig.flight.tel.t_boot = 0.0
    see(rig, {7: person})
    assert rig.mission.state == State.OBSERVE


def test_does_not_follow_someone_who_walks_away(rig):
    watching(rig)
    for i in range(20):
        rig.tick(0.5, {7: (75 + i, 75 + i)})
    assert {g[1:3] for g in rig.flight.gotos() if g[4]} == {(50, 60)}


def test_backs_away_if_closer_than_the_standoff_and_never_moves_nearer(rig):
    rig.airborne()
    rig.flight.tel.north, rig.flight.tel.east = 50, 66
    see(rig, {7: (60, 66)})                              # 10 m away: too close
    moved_to = [g for g in rig.flight.gotos() if g[4]][-1][1:3]
    assert moved_to == pytest.approx((43, 66))           # straight back to 17 m


def hover_for(rig, seconds, sim_speed=1.0, person=7):
    for _ in range(int(seconds / 0.5)):
        rig.flight.tel.t_boot += 0.5 * sim_speed
        rig.tick(0.5, {person: (75, 75)})
        if rig.mission.state != State.OBSERVE:
            return False
    return True


def test_stays_longer_for_the_behaviour_reader_but_not_forever(rig):
    watching(rig, wanted={7})
    assert hover_for(rig, 200)                           # well past observe_seconds
    assert not hover_for(rig, 60)                        # past watch_max_s (240)


def test_watch_limit_runs_on_the_drones_clock(rig):
    watching(rig, wanted={7})
    assert hover_for(rig, 1000, sim_speed=0.2)           # 200 simulator seconds


def test_battery_still_ends_a_long_watch(rig):
    watching(rig, wanted={7})
    assert hover_for(rig, 60)
    rig.flight.tel.battery_pct = 25
    assert rig.tick(0.5, {7: (75, 75)}) == State.RETURN_HOME


def test_reader_can_ask_for_a_look_at_someone_the_old_score_calls_low(rig):
    watching(rig, person=(60, 30), wanted={7})           # open ground at noon
    assert "investigating person #7: LOW" in rig.text()


def test_camera_stays_on_the_spot_when_the_tracker_changes_number(rig):
    watching(rig, wanted={7, 8})
    for _ in range(8):
        rig.tick(0.5, {8: (76, 75)})
    assert rig.mission.target_id == 8 and rig.mission.state == State.OBSERVE


def test_camera_does_not_pick_between_two_people(rig):
    watching(rig, wanted={7, 8, 9})
    for _ in range(8):
        rig.tick(0.5, {8: (76, 75), 9: (74, 75)})
    assert rig.mission.target_id == 7


# ---------- slow simulator ----------

def climb(rig, real_s, sim_speed):
    rig.flight.tel.t_boot = 50.0
    rig.mission.start()
    for _ in range(int(real_s / 0.5)):
        rig.flight.tel.t_boot += 0.5 * sim_speed
        rig.tick(0.5)
    return rig.mission.state


def test_a_slow_simulator_gets_its_full_minute_to_climb(rig):
    assert climb(rig, 300, sim_speed=0.07) == State.TAKEOFF
    rig.flight.arrive()
    assert rig.tick() == State.PATROL


def test_a_drone_that_does_not_climb_still_goes_home_after_a_minute(rig):
    assert climb(rig, 59, sim_speed=1.0) == State.TAKEOFF
    for _ in range(6):
        rig.flight.tel.t_boot += 0.5
        rig.tick(0.5)
    assert rig.mission.state == State.RETURN_HOME


@pytest.mark.parametrize("boot", [None, 1.0])
def test_take_off_limit_uses_our_clock_without_a_usable_drone_clock(rig, boot):
    rig.flight.tel.t_boot = None if boot is None else 50.0
    rig.mission.start()
    rig.flight.tel.t_boot = boot                # never sent, or the drone restarted
    rig.tick(61)
    assert rig.mission.state == State.RETURN_HOME
