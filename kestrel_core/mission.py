"""
The mission state machine: what the drone is doing and what it does next.

    TAKEOFF -> PATROL <-> SCAN
                 |         |
                 +---------+--> INVESTIGATE -> OBSERVE -> RESUME -> PATROL
    RETURN_HOME can interrupt every state (battery, geofence, lost telemetry).
    MANUAL: someone else changed the flight mode, so Kestrel stops commanding.

tick() is called ~10 times a second and never blocks: it looks at the
latest telemetry and camera reports, decides, sends at most a few commands,
and returns. That is what lets the battery check run in every state,
including mid-scan, and what makes the whole thing testable with a fake
drone and a fake clock.
"""
from __future__ import annotations

import math
import time
from enum import Enum

from .assessment import Assessor, Sighting, TrackHistory
from .config import LEVELS, Config
from .targeting import bearing_deg, gimbal_pitch_to, plan_standoff


class State(Enum):
    TAKEOFF = "TAKEOFF"
    PATROL = "PATROL"
    SCAN = "SCAN"
    INVESTIGATE = "INVESTIGATE"
    OBSERVE = "OBSERVE"
    RESUME = "RESUME"
    RETURN_HOME = "RETURN_HOME"
    MANUAL = "MANUAL"
    LANDED = "LANDED"


WAYPOINT_TOLERANCE_M = 1.5     # "close enough" to count a corner as reached
ARRIVE_TOLERANCE_M = 2.0
STANDOFF_BUFFER_M = 2.0        # back off this much further than the standoff
RESEND_S = 3.0                 # re-send targets in case a packet was lost
TAKEOFF_TIMEOUT_S = 60
INVESTIGATE_TIMEOUT_S = 90     # don't chase someone across the site forever
RESUME_TIMEOUT_S = 120
SAME_SPOT_M = 3.0              # a new number this close to a lost one is worth the camera
POINT_EVERY_S = 0.5            # how often to re-aim the gimbal
TRACK_FORGET_S = 60
SEEN_EVERY_S = 5.0             # position line for alerted people still in view
RECENT_S = 3.0                 # a person seen this recently is "present"
BATTERY_STALE_S = 10
POSITION_STALE_S = 5
PERCEPTION_GRACE_S = 30        # YOLO takes a while to load at start-up
SPOT_RADIUS_M = 15             # "same place" for the don't-reinvestigate rule
MODE_GRACE_S = 2               # mode reports can flicker during a change
ZOOM_WAIT_S = 3.0              # how long a clip waits for the zoomed view to start
HOMING_TIMEOUT_S = 900         # flying home round a corner of the fence: then just RTL
SCAN_TURNS = 4                 # 4 x 90 deg = a full look around

RANK = {level: i for i, level in enumerate(LEVELS)}
PATROLLING = (State.PATROL, State.SCAN)
AIRBORNE_AUTO = (State.TAKEOFF, State.PATROL, State.SCAN, State.INVESTIGATE,
                 State.OBSERVE, State.RESUME)


def _local_minute() -> int:
    t = time.localtime()
    return t.tm_hour * 60 + t.tm_min


class Mission:
    def __init__(self, cfg: Config, flight, assessor: Assessor, alerts, perception_ok,
                 clock=time.monotonic, minute_of_day=_local_minute, set_zoom=lambda on: None,
                 worth_watching=set):
        self.cfg = cfg
        self.flight = flight
        self.assessor = assessor
        self.alerts = alerts
        self.perception_ok = perception_ok      # (now) -> bool
        self.clock = clock
        self.minute_of_day = minute_of_day
        # () -> tracker numbers the behaviour reader needs a longer look at.
        self.worth_watching = worth_watching
        self.set_zoom = set_zoom                # turn the zoomed view on or off
        self._clip_size = None                  # (width, height) of the clip being recorded
        self._close_up_saved = False
        self.inv_alt = max(cfg.patrol_altitude_m, cfg.min_investigate_alt_m)
        self.patrol_pitch = cfg.gimbal_pitch_deg

        self.state: State | None = None
        self.tracks: dict[int, TrackHistory] = {}
        self.boxes: dict[int, tuple] = {}
        # The last frame each person was actually in, so every alert's photo
        # shows that person, not whatever the camera sees right now.
        self.evidence: dict[int, object] = {}
        self.evidence_seq: dict[int, int | None] = {}
        self._last_seen_log: dict[int, float] = {}
        self.assessments = {}
        self.alerted: dict[int, str] = {}
        self.last_report = None
        self.wp = 0
        self.lap = 1
        self.resume_point = None
        self.home = (0.0, 0.0)
        # Only with a GPS fence: the stop being flown to on the way to the
        # real target, when a straight line would cut across the fence.
        self._via = None
        self._homing = False                    # flying home ourselves, before handing over to RTL
        self.target_id = None
        self.plan = None                        # (watch point, person position then)
        self.investigated: list[tuple[float, tuple[float, float]]] = []
        self.investigated_ids: dict[int, float] = {}
        self.started = None
        self._entered = 0.0
        self._entered_drone = None              # the same moment on the drone's clock
        self._last_send = -math.inf
        self._last_point = -math.inf
        self._ai_down = False
        self._mode_bad_since = None

    # ================= main loop entry points =================

    def start(self) -> None:
        """Call once the drone is armed in GUIDED."""
        self.started = self.clock()
        if self.cfg.fence:
            tel = self.flight.telemetry()
            self.home = (tel.north, tel.east)
        if self.flight.takeoff(self.cfg.patrol_altitude_m):
            self._enter(State.TAKEOFF)
        else:
            self.alerts.warn("take-off refused by the safety gate")
            self._enter(State.LANDED)

    def tick(self, reports=()) -> State:
        now = self.clock()
        tel = self.flight.telemetry()
        for r in reports:
            self._ingest(r)
        self._forget_old(now)
        self._assess_and_alert(now)
        self._watch_perception(now)

        if self.state in AIRBORNE_AUTO:
            # Safety overrides first, every tick, whatever we were doing.
            reason = self._must_go_home(tel, now)
            if reason:
                self._go_home(reason)
            elif self._operator_took_over(tel, now):
                self.alerts.warn(f"flight mode changed to {tel.mode} outside Kestrel; "
                                 "Kestrel stops sending commands (MANUAL)")
                self._enter(State.MANUAL)

        getattr(self, f"_tick_{self.state.name.lower()}")(tel, now)
        return self.state

    def emergency_return(self, reason: str) -> None:
        """For the runner: Ctrl+C, a crash in tick(), etc."""
        if self.state not in (State.RETURN_HOME, State.MANUAL, State.LANDED):
            self._go_home(reason)

    # ================= state changes =================

    def _enter(self, state: State) -> None:
        old = self.state
        self.state = state
        self._entered = self.clock()
        self._entered_drone = self.flight.telemetry().t_boot
        self._last_send = -math.inf
        self.alerts.info(f"STATE {old.name if old else '-'} -> {state.name}")
        # Wide for patrol, zoomed as well for a closer look at someone.
        self.set_zoom(state in (State.INVESTIGATE, State.OBSERVE))
        on_enter = getattr(self, f"_on_{state.name.lower()}", None)
        if on_enter:
            on_enter()

    def _in_state_s(self, tel, now) -> float:
        """Seconds in this state as the drone lived them. A slow simulator may
        fly only 4 s in our 60, which isn't long enough to call a climb failed.
        On a real drone both clocks run at the same speed."""
        if tel.t_boot is None or self._entered_drone is None or tel.t_boot < self._entered_drone:
            return now - self._entered          # no drone clock, or the drone restarted
        return tel.t_boot - self._entered_drone

    def _go_home(self, reason: str) -> None:
        self.alerts.warn(f"returning home: {reason}")
        self._enter(State.RETURN_HOME)

    def _must_go_home(self, tel, now) -> str | None:
        if tel.battery_pct is not None and tel.battery_pct <= self.cfg.battery_return_pct:
            return f"battery at {tel.battery_pct:g}% (limit {self.cfg.battery_return_pct:g}%)"
        # No battery reading at all is as bad as a low one: we can't know.
        if tel.t_battery and now - tel.t_battery > BATTERY_STALE_S:
            return "no battery reading for over 10 s"
        if not tel.t_battery and now - self.started > BATTERY_STALE_S:
            return "never received a battery reading"
        if tel.t_position and now - tel.t_position > POSITION_STALE_S:
            return "position updates stopped"
        if not self.flight.gate.position_ok(tel.north, tel.east):
            where = "too near the fence, or past it," if self.cfg.fence else "outside the geofence"
            return f"{where} at ({tel.north:.1f}, {tel.east:.1f})"
        return None

    def _operator_took_over(self, tel, now) -> bool:
        # In GUIDED, Kestrel is in charge. Any other mode means a person (or
        # the autopilot's own failsafe) took control, and we must not fight it.
        if not tel.mode or tel.mode == "GUIDED":
            self._mode_bad_since = None
            return False
        if self._mode_bad_since is None:
            self._mode_bad_since = now
        return now - self._mode_bad_since > MODE_GRACE_S

    # ================= perception input =================

    def _ingest(self, report) -> None:
        self.last_report = report
        for d in report.detections:
            h = self.tracks.setdefault(d.track_id, TrackHistory(d.track_id))
            h.add(Sighting(report.t, d.ground))
            self.boxes[d.track_id] = d.box
            self.evidence_seq[d.track_id] = getattr(report, "seq", None)
            if report.frame is not None:
                self.evidence[d.track_id] = report.frame
        if self.state == State.OBSERVE:
            self._record(report)

    def _forget_old(self, now) -> None:
        for tid in [t for t, h in self.tracks.items() if now - h.last_seen > TRACK_FORGET_S]:
            if tid == self.target_id and self.state in (State.INVESTIGATE, State.OBSERVE):
                continue
            for d in (self.tracks, self.boxes, self.evidence, self.evidence_seq, self.assessments,
                      self.alerted, self._last_seen_log):
                d.pop(tid, None)

    def _confirmed(self, h: TrackHistory) -> bool:
        # One-frame "people" are usually shadows or posts.
        return h.frames >= self.cfg.detection["confirm_frames"]

    def _people(self, now) -> list[tuple[float, float]]:
        """Positions of everyone currently present, for the standoff rule."""
        return [h.position for h in self.tracks.values()
                if self._confirmed(h) and now - h.last_seen <= RECENT_S and h.position]

    def _assess_and_alert(self, now) -> None:
        minute = self.minute_of_day()
        for tid, h in self.tracks.items():
            if now - h.last_seen > RECENT_S:
                continue
            # Rate everyone from their first frame, so every box on screen
            # carries a level. Alerts still wait for confirm_frames: one-frame
            # "people" are usually shadows or posts.
            a = self.assessor.assess(h, minute)
            self.assessments[tid] = a
            if not self._confirmed(h):
                continue
            prev = self.alerted.get(tid)
            if a.level != "LOW" and (prev is None or RANK[a.level] > RANK[prev]):
                self.alerts.alert(tid, a, self._where(h), self.evidence.get(tid), self.boxes.get(tid),
                                  frame_no=self.evidence_seq.get(tid))
                self.alerted[tid] = a.level
                self._last_seen_log[tid] = now
            elif prev is None:
                self.alerts.info(f"person #{tid} seen: {a.explain()}")
                self.alerted[tid] = a.level
            elif (prev != "LOW" and h.position is not None and now - h.last_seen <= 1.0
                    and now - self._last_seen_log.get(tid, -math.inf) >= SEEN_EVERY_S):
                # Where an alerted person went next, for the reports.
                self.alerts.seen(tid, self._where(h))
                self._last_seen_log[tid] = now

    def _where(self, h: TrackHistory) -> str:
        if h.position is None:
            return "position unknown"
        n, e = h.position
        text = f"approx {n:.0f} m N, {e:.0f} m E of home"
        tel = self.flight.telemetry()
        if tel.lat is not None:
            # Flat-earth offset from the drone's GPS fix: fine over a few hundred metres.
            dn, de = n - tel.north, e - tel.east
            lat = tel.lat + math.degrees(dn / 6378137)
            lon = tel.lon + math.degrees(de / (6378137 * math.cos(math.radians(tel.lat))))
            text += f" (lat {lat:.6f}, lon {lon:.6f})"
        return text

    def _watch_perception(self, now) -> None:
        if now - self.started < PERCEPTION_GRACE_S:
            return
        ok = self.perception_ok(now)
        if not ok and not self._ai_down:
            self.alerts.warn("camera/AI not responding; patrolling without detection")
        elif ok and self._ai_down:
            self.alerts.info("camera/AI back online")
        self._ai_down = not ok

    # ================= TAKEOFF =================

    def _tick_takeoff(self, tel, now) -> None:
        if tel.alt >= self.cfg.patrol_altitude_m * 0.95:
            self._enter(State.PATROL)
        elif self._in_state_s(tel, now) > TAKEOFF_TIMEOUT_S:
            self._go_home("take-off did not reach patrol altitude")

    # ================= going round the fence's corners =================

    def _next_stop(self, goal, people=()):
        """Where to fly now to get to `goal`: straight there, or first to a
        corner if the fence is in the way, going round by corners that nobody
        is standing near. None if there's no safe way."""
        self._via = None
        if not self.cfg.fence:
            return goal
        tel = self.flight.telemetry()
        way = self.flight.gate.ways.find((tel.north, tel.east), tuple(goal), people, self.cfg.standoff_m)
        if way is None:
            return None
        if len(way) > 1:
            self._via = way[0]
        return way[0]

    def _at_via(self, tel) -> bool:
        return self._via is not None and math.dist((tel.north, tel.east), self._via) < WAYPOINT_TOLERANCE_M

    # ================= PATROL and SCAN =================

    def _on_patrol(self) -> None:
        self.flight.point_gimbal(self.patrol_pitch)
        self._send_waypoint()

    def _send_waypoint(self) -> None:
        now = self.clock()
        people = self._people(now)
        for _ in range(len(self.cfg.perimeter)):
            stop = self._next_stop(self.cfg.perimeter[self.wp], people)
            if stop and self.flight.goto(*stop, self.cfg.patrol_altitude_m, people=people):
                self._last_send = now
                return
            # A person is standing within the standoff of this corner: skip it
            # rather than fly at them.
            self.alerts.info(f"skipping waypoint {self.wp + 1}: not safe right now")
            self._next_waypoint()
        self._go_home("no waypoint is safe to fly to")

    def _next_waypoint(self) -> None:
        self.wp = (self.wp + 1) % len(self.cfg.perimeter)
        if self.wp == 0:
            self.lap += 1
            self.alerts.info(f"--- lap {self.lap} ---")

    def _tick_patrol(self, tel, now) -> None:
        if self._maybe_investigate(tel, now):
            return
        n, e = self.cfg.perimeter[self.wp]
        if math.dist((tel.north, tel.east), (n, e)) < WAYPOINT_TOLERANCE_M:
            self.alerts.info(f"reached waypoint {self.wp + 1} ({n:g}, {e:g}); battery "
                             f"{tel.battery_pct}%; scanning")
            self._enter(State.SCAN)
        elif self._at_via(tel) or now - self._last_send > RESEND_S:
            # Re-aim too: a lost or early (mount not ready) gimbal command
            # would otherwise leave the camera wherever it was.
            self.flight.point_gimbal(self.patrol_pitch)
            self._send_waypoint()

    def _on_scan(self) -> None:
        self._turns = 0
        self._next_turn = self.clock()

    def _tick_scan(self, tel, now) -> None:
        if self._maybe_investigate(tel, now):
            return
        if now < self._next_turn:
            return
        if self._turns >= SCAN_TURNS:
            self._next_waypoint()
            self._enter(State.PATROL)
            return
        # Turn in 90 deg steps and wait for each, without sleeping: the
        # battery and safety checks keep running between steps.
        self.flight.turn(90, self.cfg.scan_speed_dps)
        self._turns += 1
        self._next_turn = now + 90 / self.cfg.scan_speed_dps + 0.5

    def _maybe_investigate(self, tel, now) -> bool:
        if not self.perception_ok(now):
            return False
        best = None
        wanted = self.worth_watching()
        for tid, a in self.assessments.items():
            h = self.tracks.get(tid)
            if (h is None or not self._confirmed(h) or (RANK[a.level] < RANK[self.cfg.investigate_at] and tid not in wanted)
                    or now - h.last_seen > 1.0 or h.position is None
                    or self._recently_investigated(tid, h.position, now)):
                continue
            if best is None or (tid in wanted, a.score) > (best in wanted, self.assessments[best].score):
                best = tid
        if best is None:
            return False
        # Remember where we left the route so we can pick it up again.
        self.resume_point = (tel.north, tel.east)
        self.target_id = best
        self._enter(State.INVESTIGATE)
        return True

    def _recently_investigated(self, tid, pos, now) -> bool:
        limit = self.cfg.reinvestigate_after_s
        if tid in self.investigated_ids and now - self.investigated_ids[tid] < limit:
            return True
        # Track IDs can change after the drone flies off and comes back,
        # so also remember the place.
        return any(now - t < limit and math.dist(p, pos) < SPOT_RADIUS_M for t, p in self.investigated)

    # ================= INVESTIGATE and OBSERVE =================

    def _on_investigate(self) -> None:
        self.plan = None
        a = self.assessments[self.target_id]
        self.alerts.info(f"investigating person #{self.target_id}: {a.explain()}")

    def _tick_investigate(self, tel, now) -> None:
        if self._lost_or_blind(now):
            return
        self._follow(tel, now)
        if self.state != State.INVESTIGATE:
            return  # _follow gave up
        if self.plan and math.dist((tel.north, tel.east), self.plan[0]) < ARRIVE_TOLERANCE_M:
            self._enter(State.OBSERVE)
        elif self._in_state_s(tel, now) > INVESTIGATE_TIMEOUT_S:
            self.alerts.info("could not reach a watch point in time; resuming patrol")
            self._enter(State.RESUME)

    def _on_observe(self) -> None:
        self._observe_until = self.clock() + self.cfg.observe_seconds
        self._watch_start = self._drone_time()
        h = self.tracks[self.target_id]
        frame = self.evidence.get(self.target_id)
        self._clip_size = None
        self._close_up_saved = False
        # With a zoom camera, _record starts the clip once the zoomed view is up.
        if frame is not None and not self.cfg.camera["zoom_udp_port"]:
            self._start_clip(frame)
        self.alerts.alert(self.target_id, self.assessments[self.target_id], self._where(h),
                          frame, self.boxes.get(self.target_id),
                          frame_no=self.evidence_seq.get(self.target_id),
                          note=f"observing for {self.cfg.observe_seconds:g} s")

    def _start_clip(self, frame) -> None:
        self._clip_size = (frame.shape[1], frame.shape[0])
        self.alerts.start_clip(self.target_id, self._clip_size)

    def _record(self, report) -> None:
        """Add this moment to the clip, zoomed if we can, and save one close-up."""
        if self._clip_size is None:
            if report.zoom_frame is not None:
                self._start_clip(report.zoom_frame)
            elif report.frame is not None and self.clock() - self._entered > ZOOM_WAIT_S:
                self._start_clip(report.frame)
        # One clip can't change picture size, so stick with the view it began in.
        for f in (report.zoom_frame, report.frame):
            if f is not None and (f.shape[1], f.shape[0]) == self._clip_size:
                self.alerts.add_frame(f)
                break
        close = self._close_up()
        if close is not None and not self._close_up_saved:
            self._close_up_saved = True
            path = self.alerts.snapshot(close[0], self.target_id,
                                        self.assessments[self.target_id].level, close[1], suffix="_zoom")
            if path:
                self.alerts.info(f"close-up saved: {path}")

    def _close_up(self):
        """(zoomed picture, target's box in it) if the latest one shows them."""
        r = self.last_report
        if r is None or r.zoom_frame is None:
            return None
        return next(((r.zoom_frame, d.zoom_box) for d in r.detections
                     if d.track_id == self.target_id and d.zoom_box is not None), None)

    def _tick_observe(self, tel, now) -> None:
        self._look_at_same_spot(now)
        if self._lost_or_blind(now):
            return
        self._follow(tel, now)
        # Somebody still doing something that takes minutes to judge: stay,
        # up to a limit, so one person can't hold the drone all night.
        longer = (self.target_id in self.worth_watching()
                  and self._drone_time() - self._watch_start < self.cfg.behaviour["watch_max_s"])
        if self.state == State.OBSERVE and now >= self._observe_until and not longer:
            self.alerts.info(f"finished observing person #{self.target_id}")
            self._enter(State.RESUME)

    def _drone_time(self) -> float:
        # Simulator time in the simulator, which can run slower than ours.
        t = self.flight.telemetry().t_boot
        return self.clock() if t is None else t

    def _look_at_same_spot(self, now) -> None:
        """If the tracker lost the person but sees exactly one somebody at the
        same spot, keep the camera there. This only aims the camera: it doesn't
        claim they're the same person, and the new number is timed from zero."""
        old = self.tracks.get(self.target_id)
        if old is None or old.position is None or now - old.last_seen < 1.0:
            return
        there = [tid for tid, h in self.tracks.items()
                 if tid != self.target_id and self._confirmed(h) and now - h.last_seen < 1.0
                 and h.position and math.dist(h.position, old.position) <= SAME_SPOT_M
                 and tid in self.assessments]
        if len(there) == 1:
            self.alerts.info(f"person #{self.target_id} lost; watching #{there[0]} at the same spot")
            self.target_id = there[0]

    def _lost_or_blind(self, now) -> bool:
        if not self.perception_ok(now):
            self.alerts.warn("camera/AI stopped while investigating; resuming patrol")
            self._enter(State.RESUME)
            return True
        h = self.tracks.get(self.target_id)
        if h is None or now - h.last_seen > self.cfg.lost_timeout_s:
            self.alerts.info(f"lost sight of person #{self.target_id} for "
                             f"{self.cfg.lost_timeout_s:g} s; resuming patrol")
            self._enter(State.RESUME)
            return True
        return False

    def _follow(self, tel, now) -> None:
        """Hover where we are and turn the camera to the person.

        Kestrel doesn't chase: if they walk off, it stays put and looks. It
        only moves to back away from someone closer than the standoff."""
        person = self.tracks[self.target_id].position
        if person is None:
            return
        drone = (tel.north, tel.east)
        horiz = math.dist(drone, person)
        people = self._people(now)
        if self.plan is None or horiz < self.cfg.standoff_m:
            def allowed(p):
                return not self.flight.gate.check_target(
                    p[0], p[1], self.inv_alt, investigating=True, people=people)
            point = None
            if horiz >= self.cfg.standoff_m:
                point = drone if allowed(drone) else None
            # Only ever used to move away from them, never closer.
            if point is None and horiz < self.cfg.standoff_m + STANDOFF_BUFFER_M:
                point = plan_standoff(drone, person, self.cfg.standoff_m, allowed, STANDOFF_BUFFER_M)
            if point is None:
                self.alerts.info(f"no safe place to watch person #{self.target_id} from; resuming patrol")
                self._enter(State.RESUME)
                return
            self.plan = (point, person)
            self._last_send = -math.inf
        if now - self._last_send >= 1.0:
            # Re-sent every second so the nose (and camera) tracks the person.
            if not self.flight.goto(*self.plan[0], self.inv_alt, yaw_deg=bearing_deg(drone, person),
                                    investigating=True, people=people):
                self.alerts.info("watch point refused by safety gate; resuming patrol")
                self._enter(State.RESUME)
                return
            self._last_send = now
        if now - self._last_point >= POINT_EVERY_S:
            self.flight.point_gimbal(gimbal_pitch_to(tel.alt, horiz))
            self._last_point = now

    # ================= RESUME =================

    def _on_resume(self) -> None:
        clip = self.alerts.stop_clip()
        if clip:
            self.alerts.info(f"evidence clip saved: {clip}")
        h = self.tracks.get(self.target_id)
        now = self.clock()
        if self.target_id is not None:
            self.investigated_ids[self.target_id] = now
            if h and h.position:
                self.investigated.append((now, h.position))
        self.target_id = None
        self.plan = None
        self.flight.point_gimbal(self.patrol_pitch)
        self._send_resume()

    def _send_resume(self) -> None:
        people = self._people(self.clock())
        stop = self._next_stop(self.resume_point, people) if self.resume_point else None
        if stop is None or not self.flight.goto(
                *stop, self.cfg.patrol_altitude_m, people=people):
            self._enter(State.PATROL)   # carry on to the next corner instead
            return
        self._last_send = self.clock()

    def _tick_resume(self, tel, now) -> None:
        if math.dist((tel.north, tel.east), self.resume_point) < ARRIVE_TOLERANCE_M \
                or self._in_state_s(tel, now) > RESUME_TIMEOUT_S:
            self._enter(State.PATROL)
        elif self._at_via(tel) or now - self._last_send > RESEND_S:
            self._send_resume()

    # ================= RETURN_HOME / MANUAL / LANDED =================

    def _on_return_home(self) -> None:
        self.alerts.stop_clip()
        self._rtl_tries = 0
        # RTL flies home in a straight line. If that would cross the fence,
        # fly round first and hand over to RTL once the line home is clear.
        self._homing = self.cfg.fence and not self._home_is_clear()
        if self._homing:
            self.alerts.info("the straight line home crosses the fence; flying round it first")
            self._fly_homewards()
        else:
            self._rtl()

    def _rtl(self) -> None:
        self._homing = False
        self.flight.rtl()
        self._rtl_tries += 1
        self._last_send = self.clock()

    def _home_is_clear(self) -> bool:
        tel = self.flight.telemetry()
        return self.flight.gate.ways.open((tel.north, tel.east), self.home)

    def _fly_homewards(self) -> None:
        stop = self._next_stop(self.home)
        if stop is None or not self.flight.goto(*stop, self.cfg.patrol_altitude_m):
            self.alerts.warn("no safe way round; going straight home")
            self._rtl()
            return
        self._last_send = self.clock()

    def _tick_homing(self, tel, now) -> None:
        if self._operator_took_over(tel, now):
            self._homing = False
            self.alerts.warn(f"flight mode changed to {tel.mode} outside Kestrel; "
                             "Kestrel stops sending commands (MANUAL)")
            self._enter(State.MANUAL)
        elif self._home_is_clear():
            self._rtl()
        elif (now - tel.t_position > POSITION_STALE_S or self._in_state_s(tel, now) > HOMING_TIMEOUT_S
              or (tel.battery_pct is not None and tel.battery_pct <= self.cfg.battery_return_pct / 2)):
            # Blind, stuck or nearly empty: getting down matters more.
            self.alerts.warn("can't keep flying round; going straight home")
            self._rtl()
        elif self._at_via(tel) or now - self._last_send > RESEND_S:
            self._fly_homewards()

    def _tick_return_home(self, tel, now) -> None:
        if not tel.armed and now - self._entered > 2:
            self.alerts.info("landed and disarmed")
            self._enter(State.LANDED)
            return
        if self._homing:
            self._tick_homing(tel, now)
            return
        if tel.mode not in ("RTL", "LAND") and now - self._last_send > RESEND_S:
            # The mode change didn't stick; try again, then fall back to LAND
            # so we never end up just hovering.
            if self._rtl_tries < 3:
                self.flight.rtl()
                self._rtl_tries += 1
            else:
                self.alerts.warn("RTL not accepted; landing where we are")
                self.flight.land()
            self._last_send = now

    def _tick_manual(self, tel, now) -> None:
        if not tel.armed:
            self._enter(State.LANDED)
        elif tel.mode == "GUIDED":
            # The operator handed control back.
            self.alerts.info("back in GUIDED; resuming patrol")
            self.resume_point = (tel.north, tel.east)
            self._mode_bad_since = None
            self._enter(State.RESUME)

    def _tick_landed(self, tel, now) -> None:
        pass
