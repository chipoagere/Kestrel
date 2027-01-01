"""
Step 1, Track: remember where each temporary number has been.

The numbers come from ByteTrack and only mean "the same shape in the video a
moment ago". A person who leaves the picture and comes back may get a new
number. We never guess that two numbers are the same person.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from statistics import median

BUCKET_S = 0.5      # frames this close together are blended into one point


@dataclass
class Observation:
    """One person in one camera frame: everything the rules may know."""
    t: float                                # seconds
    person: int                             # temporary tracker number
    ground: tuple[float, float] | None      # (north, east) metres; None = can't tell
    error_m: float = 1.0                    # how far out `ground` could be
    detector: float = 0.9                   # how sure the AI is that it's a person, 0 to 1


@dataclass
class Point:
    """About half a second of observations, blended. north None = can't tell."""
    t: float
    north: float | None
    east: float | None
    error_m: float
    detector: float


class PersonTrack:
    def __init__(self, person: int, keep_s: float):
        self.person = person
        self.keep_s = keep_s
        self.points: deque[Point] = deque()
        self._bucket: list[Observation] = []
        self.last_t: float | None = None

    def add(self, o: Observation) -> Point | None:
        """Add one frame. Returns the finished point when half a second is up."""
        done = None
        if self._bucket and o.t - self._bucket[0].t >= BUCKET_S:
            done = self._blend()
            self.points.append(done)
            self._bucket = []
            while o.t - self.points[0].t > self.keep_s:
                self.points.popleft()
                if not self.points:
                    break
        self._bucket.append(o)
        self.last_t = o.t
        return done

    def _blend(self) -> Point:
        # The median ignores one wild frame; an average would be dragged by it.
        seen = [o for o in self._bucket if o.ground is not None]
        t = self._bucket[0].t
        sure = median(o.detector for o in self._bucket)
        if len(seen) * 2 < len(self._bucket):
            return Point(t, None, None, 0.0, sure)
        return Point(t, median(o.ground[0] for o in seen), median(o.ground[1] for o in seen),
                     median(o.error_m for o in seen), sure)
