"""
Runs the five steps on live camera reports, next to the old scoring.

It only writes to its own records: it can't move the drone, and if it breaks
it switches itself off and the flight carries on.
"""
from __future__ import annotations

import math
import time

from . import explain, measure, recognise
from . import score as scoring
from .tracks import Observation, PersonTrack

FORGET_S = 120          # drop a track this long after it was last seen


def _local_minute() -> int:
    t = time.localtime()
    return t.tm_hour * 60 + t.tm_min


class BehaviourReader:
    def __init__(self, cfg, records=None, say=print, minute_of_day=_local_minute,
                 photo=lambda frame, person, level, box: None):
        self.cfg, self.records, self.say = cfg, records, say
        self.s = cfg.behaviour
        self.minute_of_day = minute_of_day
        self.photo = photo                      # saves a picture, returns its path or None
        self._report_now = None                 # the camera report being read
        self.people: dict[int, PersonTrack] = {}
        # (person, behaviour) -> [highest level reported, when it was last seen going on]
        self.told: dict[tuple[int, str], list] = {}
        self._watch: set[int] = set()           # people worth hovering for
        self.broken = False
        self._t = None
        self._pose = None                       # (time, heading) to work out how fast we're turning
        self._turn = 0.0
        try:
            if records:
                records.delete_old()            # even if nobody is seen this run
        except OSError as e:
            say(f"could not delete old tracking data: {e}")

    # ---------- camera reports in ----------

    def process(self, reports) -> None:
        """Called from the flight loop, so it must never raise."""
        if self.broken:
            return
        try:
            for r in reports:
                self._report_now = r
                self.observe(*self.from_report(r))
            self._report_now = None             # don't hold on to the picture
        except Exception as e:
            self.broken = True
            self._watch.clear()
            self.say(f"behaviour reader stopped: {e!r}; the flight is not affected")

    def from_report(self, r) -> tuple[float | None, list[Observation]]:
        """Camera report -> (time, observations)."""
        pose = r.pose
        if pose is None or pose.t_boot is None:
            return None, []
        # Use the drone's clock: in a slow simulator, three minutes on this
        # computer's clock may be only 40 seconds for the people in it.
        t = pose.t_boot
        if self._pose and t > self._pose[0]:
            change = (pose.heading_deg - self._pose[1] + 180) % 360 - 180
            self._turn = change / (t - self._pose[0])
        if not self._pose or t != self._pose[0]:
            self._pose = (t, pose.heading_deg)
        out = []
        for d in r.detections:
            ground, error = d.ground, 0.0
            too_small = d.box[3] - d.box[1] < self.s["position"]["min_person_px"]
            # Feet below the picture: the bottom of the box isn't the ground.
            feet_cut = r.frame is not None and d.box[3] >= r.frame.shape[0] - 2
            if too_small or feet_cut:
                ground = None
            if ground is not None:
                away = math.dist(ground, (pose.north, pose.east))
                error = measure.ground_error(away, pose.alt, self._turn)
            out.append(Observation(t, d.track_id, ground, error, d.confidence))
        return t, out

    # ---------- the five steps ----------

    def observe(self, t: float | None, observations: list[Observation]) -> list[str]:
        """One frame's worth of people. Returns any new alert sentences."""
        if t is None:
            return []
        if self._t is not None and t < self._t - 1:     # the drone restarted: its clock went back
            self.people.clear()
            self._watch.clear()
            self.told.clear()
        self._t = t
        new = []
        for o in observations:
            track = self.people.get(o.person)
            if track is None:
                r = self.s["near_fence"]
                # Twice the longest limit, so a stay with gaps still fits.
                track = self.people[o.person] = PersonTrack(o.person, 2 * r["very_long_s"])
            point = track.add(o)                                            # 1. Track
            if point is None:
                continue
            if self.records:
                self.records.track(o.person, point)
            new += self._judge(track, point.t)
        for person in [p for p, tr in self.people.items() if t - tr.last_t > FORGET_S]:
            del self.people[person]
            self._watch.discard(person)
        self.told = {k: v for k, v in self.told.items() if t - v[1] <= FORGET_S}
        return new

    def worth_watching(self) -> set[int]:
        """People the drone should keep looking at, so there's time to judge."""
        return set(self._watch)

    def _judge(self, track: PersonTrack, t: float) -> list[str]:
        points, minute, new = list(track.points), self.minute_of_day(), []
        maybe = recognise.may_be_staying(points[-60:], self.s)     # the last half minute
        if maybe and not scoring.normal_here(maybe, self.cfg, minute):
            self._watch.add(track.person)
        else:
            self._watch.discard(track.person)
        for rule in recognise.RULES:
            b = rule(points, self.s)                                        # 2. Measure, 3. Recognise
            if b is None:
                continue
            s = scoring.score(b, self.cfg, minute)                          # 4. Score
            if self._is_news(track.person, b.name, s.level, t):
                text = self._report(track.person, b, s)
                if text:
                    new.append(text)
        return new

    def _is_news(self, person: int, name: str, level: str | None, t: float) -> bool:
        """True the first time, and again only if the level goes up."""
        if level is None and name != recognise.CANT_TELL:
            return False
        rank = scoring.LEVELS.index(level) if level else -1
        before = self.told.get((person, name))
        # Unseen for longer than a stay can survive: it ended, this is a new one.
        if before is None or t - before[1] > self.s["near_fence"]["lost_s"] + 5:
            self.told[person, name] = [rank, t]
            return True
        before[1] = t
        if rank > before[0]:
            before[0] = rank
            return True
        return False

    def _save_photo(self, person: int, level: str) -> str | None:
        """The very frame that led to the alert, with the person boxed."""
        r = self._report_now
        box = next((d.box for d in r.detections if d.track_id == person), None) if r else None
        return self.photo(r.frame, person, level, box) if box and r.frame is not None else None

    def _report(self, person: int, b, s) -> str | None:
        if b.name == recognise.CANT_TELL:
            self.say(f"behaviour: can't tell what person #{person} is doing "
                     "(too small, cut off or too far away to place)")
            return None
        text = explain.sentence(b, s, self.s)                               # 5. Explain
        alert_id = ""
        if self.records:
            alert_id = self.records.alert({
                "person": person, "level": s.level, "text": text, "behaviour": b.name,
                "place": b.place or b.towards, "north": round(b.position[0], 1), "east": round(b.position[1], 1),
                "watched_s": round(b.watched_s), "span_s": round(b.span_s),
                "confidence": b.confidence, "doubts": b.doubts,
                "photo": self._save_photo(person, s.level), "points": s.points, "why": s.why})
        self.say(f"BEHAVIOUR {text}" + (f" [{alert_id}]" if alert_id else ""))
        return text
