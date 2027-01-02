"""
Animated test people: scripted Gazebo actors, plus a record of the truth.

Each scenario is a list of steps ("walk these points", "pace for 90 s").
From it we make two things that can't disagree, because both come from the
same samples: the actor Gazebo plays, and a truth file saying who did what,
where and when, to score the behaviour reader against later.

Things Gazebo (Jetty, gz-sim 10.7) does with actors that shaped this file:
  * They can be added while the simulator runs, but never removed or moved.
    So every script ends with the person dropping far below the ground, and
    every run uses a new actor name.
  * <loop>false</loop> freezes the actor at its first point. We leave looping
    on and make the final, hidden step last for days.
  * Scripts run on simulator time. This PC's simulator can run slower than
    real time, so the truth file keeps both clocks.
  * <interpolate_x> matches the stride to the ground covered, but hangs
    Gazebo if the clip doesn't move forward. Only the walk and run clips use it.

Positions are (north, east) metres from take-off, as everywhere in Kestrel.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field, replace
from xml.sax.saxutils import escape

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import clips  # noqa: E402
from kestrel_core import geometry  # noqa: E402

WORLD = "iris_runway"
FUEL_DIR = os.path.expanduser("~/models/actor/meshes")   # "actor" by Mingfei, from Fuel
CUSTOM_DIR = os.path.join(HERE, "actors")                # your own Mixamo files
TRUTH_DIR = os.path.join(HERE, "truth")
CUSTOM_CLIPS = ("dig", "crouch", "climb", "carry")
FUEL_CLIPS = ("walk", "run", "stand")
STRIDE_CLIPS = ("walk", "run")
LEVEL_CLIPS = STRIDE_CLIPS + ("stand",)     # hips stay at one height (within a centimetre)

# Fuel's figures face Gazebo's x axis; Mixamo's, once converted, face -y.
# Turn them a quarter so they walk forwards rather than sideways.
CUSTOM_TURN = math.pi / 2

SAMPLE_S = 0.25          # spacing of the points given to Gazebo
HIP_SAMPLE_S = 0.1       # finer, for clips that crouch and rise
TURN_S = 0.6             # time to turn on the spot at a corner
LEAD_S = 2.0             # simulator seconds between adding a person and them appearing
HIDDEN_Z = -50.0
GONE = "gone"            # a step where the person is out of sight; not in the truth
GONE_S = 5.0
LOOPS = 100              # how many rounds of the truth to write for someone who never stops
HIDDEN_FOR_S = 1_000_000

Point = tuple[float, float]


@dataclass
class Step:
    action: str                  # the truth label, e.g. "pace"
    clip: str                    # the animation that shows it
    points: list[Point]          # one point = stay there
    speed: float = 0.0           # m/s along the points
    seconds: float = 0.0         # how long, if staying or going back and forth
    back_and_forth: bool = False
    facing_deg: float = 90.0     # compass direction, if staying put and nothing came before


@dataclass
class Scenario:
    person: str
    about: str
    steps: list[Step]

    def clips(self) -> set[str]:
        return {s.clip for s in self.steps}


# Placed for the patrol in kestrel_sim.yaml. At 10 m up, looking 45 degrees
# down, the camera sees people roughly 5 to 20 m ahead: not underneath, and not
# far away. tests/test_animated_people.py checks everyone gets looked at.
SCENARIOS = {
    "worker": Scenario("worker", "worker walking round inside the pit", [
        Step("walk", "walk", [(7, 2), (15, 2), (15, 8), (7, 8), (7, 2)] * 3, speed=1.2)]),
    # Short legs, so they stay inside the 5 m loitering radius the whole time.
    "pace": Scenario("pacer", "person pacing beside the fuel store for 90 s", [
        Step("pace", "walk", [(23.5, 39), (27, 39)], speed=1.0, seconds=90, back_and_forth=True)]),
    "run": Scenario("runner", "person running to the north fence", [
        Step("run", "run", [(57, 20), (35, 20)], speed=4.0),
        Step("stand", "stand", [(35, 20)], seconds=15)]),
    "linger": Scenario("lingerer", "person standing just outside the north fence for 4 min", [
        Step("stand", "stand", [(34.5, 14)], seconds=240, facing_deg=180)]),
    "pass": Scenario("passer", "person walking past, outside the north fence", [
        Step("walk", "walk", [(37, -5), (37, 23)], speed=1.3)]),
    "dig": Scenario("digger", "person digging in the pit", [
        Step("dig", "dig", [(10, 5)], seconds=40)]),
    "crouch": Scenario("croucher", "person crouching beside the fuel store", [
        Step("crouch", "crouch", [(23.5, 37)], seconds=40)]),
    "climb": Scenario("climber", "person climbing at the north fence", [
        Step("climb", "climb", [(31.5, 20)], seconds=30, facing_deg=180)]),
    "carry": Scenario("carrier", "person carrying something away from the fuel store", [
        Step("carry", "carry", [(24, 38), (14, 38)], speed=1.0)]),
}


# ---------- animation files ----------

def clip_path(name: str) -> str:
    return os.path.join(FUEL_DIR if name in FUEL_CLIPS else CUSTOM_DIR, f"{name}.dae")


def clip_problem(name: str) -> str | None:
    """Why this clip can't be used, or None if it's fine."""
    path = clip_path(name)
    if os.path.exists(path):
        try:
            return "; ".join(f"{path}: {p}" for p in clips.load(path).problems()) or None
        except clips.ClipError as e:
            return f"{path}: {e}"
    if name in FUEL_CLIPS:
        return f"{path} is missing; run: python3 sim/people.py download"
    if os.path.exists(path[:-4] + ".fbx"):
        return (f"{name}.fbx is there but Gazebo needs {name}.dae; run: "
                "sim/convert_fbx.sh (needs Blender 4.5 or older)")
    return f"add sim/actors/{name}.dae (Mixamo, format Collada, With Skin)"


# ---------- where someone is at each moment ----------

@dataclass
class Sample:
    t: float            # seconds since the step began
    north: float
    east: float
    yaw: float          # Gazebo yaw, radians, unwrapped


def _legs(step: Step):
    """(from, to, seconds) for each straight walk or stop in the step."""
    pts = step.points
    if len(pts) == 1:
        yield pts[0], pts[0], step.seconds
        return
    if step.back_and_forth:
        left, there = step.seconds, True
        while left > 1e-6:
            a, b = (pts[0], pts[1]) if there else (pts[1], pts[0])
            full = math.dist(a, b) / step.speed
            f = min(1.0, max(0.0, left - TURN_S) / full)
            yield a, (a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])), min(left, full + TURN_S)
            left -= full + TURN_S
            there = not there
        return
    for a, b in zip(pts, pts[1:]):
        if a != b:
            yield a, b, math.dist(a, b) / step.speed + TURN_S


def samples(step: Step, yaw: float | None = None) -> list[Sample]:
    out, t0 = [], 0.0
    for a, b, secs in _legs(step):
        moving = a != b
        want = math.atan2(b[0] - a[0], b[1] - a[1]) if moving else (
            math.radians(90 - step.facing_deg) if yaw is None else yaw)
        start = want if yaw is None else yaw
        # Turn the short way round.
        want = start + (want - start + math.pi) % (2 * math.pi) - math.pi
        turn = min(TURN_S, secs)
        times = {0.0, secs, turn} | {i * SAMPLE_S for i in range(1, int(secs / SAMPLE_S) + 1)}
        for t in sorted(times):
            if out and t == 0.0:
                continue            # same instant as the end of the previous leg
            f = min(1.0, t / turn) if turn else 1.0
            g = max(0.0, t - TURN_S) / (secs - TURN_S) if moving and secs > TURN_S else 0.0
            out.append(Sample(t0 + t, a[0] + g * (b[0] - a[0]), a[1] + g * (b[1] - a[1]),
                              start + f * (want - start)))
        t0, yaw = t0 + secs, want
    # Two samples a hair apart (float rounding) would give Gazebo zero-length time.
    return [s for i, s in enumerate(out) if i == 0 or s.t - out[i - 1].t > 1e-6]


@dataclass
class Played:
    """A scenario laid out in time: (step, seconds from the start, samples)."""
    parts: list[tuple[Step, float, list[Sample]]] = field(default_factory=list)
    seconds: float = 0.0


def lay_out(sc: Scenario, repeat: int = 1, gap: bool = False) -> Played:
    """gap: vanish for GONE_S after every round, the last one too. Then each
    round is exactly the same, so Gazebo can loop one of them."""
    p, yaw = Played(), None
    steps = list(sc.steps)
    if gap or sc.steps[0].points[0] != sc.steps[-1].points[-1] or sc.steps[-1].back_and_forth:
        # Starting again somewhere else: vanish first, or they'd seem to teleport.
        steps.append(Step(GONE, sc.steps[0].clip, [sc.steps[0].points[0]], seconds=GONE_S))
    steps = steps * repeat
    if steps[-1].action == GONE and not gap:
        steps.pop()
    for step in steps:
        ss = samples(step, yaw)
        p.parts.append((step, p.seconds, ss))
        p.seconds += ss[-1].t
        yaw = ss[-1].yaw
    return p


def stands_still(sc: Scenario) -> bool:
    return all(s.clip == "stand" and len(s.points) == 1 for s in sc.steps)


# ---------- the Gazebo actor ----------

def _without_waiting(ss: list[Sample]) -> list[Sample]:
    """Drop the samples in the middle of a wait: only its two ends matter."""
    def same(a, b):
        return (a.north, a.east, a.yaw) == (b.north, b.east, b.yaw)
    return [s for i, s in enumerate(ss)
            if i in (0, len(ss) - 1) or not (same(ss[i - 1], s) and same(s, ss[i + 1]))]


def _with_clip_detail(ss: list[Sample], clip: "clips.Clip") -> list[Sample]:
    """Extra samples for clips whose hips go up and down: every HIP_SAMPLE_S,
    and just before and after each repeat, where the height can jump."""
    end = ss[-1].t
    times = {s.t for s in ss} | {i * HIP_SAMPLE_S for i in range(int(end / HIP_SAMPLE_S) + 1)}
    for k in range(1, int(end / clip.length_s) + 1):
        times |= {k * clip.length_s - 0.005, k * clip.length_s + 0.005}
    times = [t for t in sorted(times) if t <= end]
    times = [t for i, t in enumerate(times) if i == 0 or t - times[i - 1] > 1e-3]
    at = [s.t for s in ss]
    n, e, yaw = (np.interp(times, at, [getattr(s, k) for s in ss]) for k in ("north", "east", "yaw"))
    return [Sample(*v) for v in zip(times, n.tolist(), e.tolist(), yaw.tolist())]


def _hip_height(clip: "clips.Clip", name: str, t: float) -> float:
    # Stride clips play by distance, not time, and their hips barely move.
    return float(clip.hip_heights.mean()) if name in LEVEL_CLIPS else clip.hip_at(t)


def actor_sdf(name: str, played: Played, added_at: float, loop: bool = False) -> str:
    """The actor, hidden for LEAD_S after `added_at` (simulator seconds).
    loop: `played` is one round, laid out with a gap, to go on for ever.

    Keep the waypoints few: Gazebo works through all of them on every step, so
    nine people with 20 rounds each written out ran at a third of the speed."""
    used = sorted({s.clip for s, _, _ in played.parts})
    loaded = {c: clips.load(clip_path(c)) for c in used}
    hide_clip = played.parts[0][0].clip
    skin = clip_path(hide_clip)          # each file is both the body and the movement
    first, last = played.parts[0][2][0], played.parts[-1][2][-1]
    trajectories = [(hide_clip, [(0, first, HIDDEN_Z), (LEAD_S, first, HIDDEN_Z)])]
    for step, _, ss in played.parts:
        c = loaded[step.clip]
        if step.action == GONE or step.clip in LEVEL_CLIPS:
            ss = _without_waiting(ss)
        else:
            ss = _with_clip_detail(ss, c)
        if loop and step is played.parts[-1][0]:
            # The next round starts with LEAD_S of hiding, so hide less here.
            ss = [replace(s, t=s.t * (1 - LEAD_S / GONE_S)) for s in ss]
        trajectories.append((step.clip, [
            (s.t, s if step.clip in STRIDE_CLIPS else replace(s, yaw=s.yaw + c.unturn_at(s.t)),
             HIDDEN_Z if step.action == GONE else _hip_height(c, step.clip, s.t)) for s in ss]))
    if not loop:
        trajectories.append((hide_clip, [(0, last, HIDDEN_Z), (HIDDEN_FOR_S, last, HIDDEN_Z)]))

    x = ['<?xml version="1.0"?>', '<sdf version="1.9">', f'<actor name="{escape(name)}">',
         f"<skin><filename>{escape(skin)}</filename><scale>1.0</scale></skin>"]
    for c in used:
        x.append(f'<animation name="{c}"><filename>{escape(clip_path(c))}</filename><scale>1.0</scale>'
                 f"<interpolate_x>{'true' if c in STRIDE_CLIPS else 'false'}</interpolate_x></animation>")
    x.append(f"<script><loop>true</loop><delay_start>{added_at:.3f}</delay_start>"
             "<auto_start>true</auto_start>")
    for i, (clip, points) in enumerate(trajectories):
        turn = CUSTOM_TURN if clip in CUSTOM_CLIPS else 0.0
        x.append(f'<trajectory id="{i}" type="{clip}">')
        # Gazebo: x is east, y is north.
        x += [f"<waypoint><time>{t:.3f}</time><pose>{s.east:.3f} {s.north:.3f} {z:.3f} 0 0 {s.yaw + turn:.4f}"
              "</pose></waypoint>" for t, s, z in points]
        x.append("</trajectory>")
    x += ["</script>", "</actor>", "</sdf>"]
    return "\n".join(x)


# ---------- talking to Gazebo ----------

def _gz(*args, timeout: float = 10) -> str:
    try:
        r = subprocess.run(["gz", *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return ""
    return r.stdout


def sim_time() -> float | None:
    """Simulator seconds, or None if Gazebo isn't answering."""
    m = re.search(r"sim_time\s*\{([^}]*)\}", _gz("topic", "-e", "-t", f"/world/{WORLD}/stats", "-n", "1"))
    if not m:
        return None
    part = {k: int(v) for k, v in re.findall(r"\b(sec|nsec):\s*(\d+)", m.group(1))}
    return part.get("sec", 0) + part.get("nsec", 0) / 1e9


def add_actor(sdf: str, name: str) -> bool:
    folder = os.path.join(tempfile.gettempdir(), f"kestrel_people_{os.getuid()}")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, f"{name}.sdf")
    with open(path, "w") as f:
        f.write(sdf)
    return "true" in _gz("service", "-s", f"/world/{WORLD}/create", "--reqtype", "gz.msgs.EntityFactory",
                         "--reptype", "gz.msgs.Boolean", "--timeout", "5000",
                         "--req", f'sdf_filename: "{path}"')


# ---------- the truth ----------

def where(points: list[Point], zones) -> dict:
    """Which zones the points touch, else the nearest zone and how far."""
    inside = [z.name for z in zones if any(geometry.point_in_polygon(p, z.points) for p in points)]
    out = {"zones": inside}
    if not inside and zones:
        d, name = min((min(geometry.distance_to_boundary(p, z.points) for p in points), z.name) for z in zones)
        out["nearest_zone"], out["metres_away"] = name, round(d, 1)
    return out


def _iso(wall: float | None) -> str | None:
    return None if wall is None else time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(wall))


class Truth:
    """One scenario run, saved as sim/truth/<time>_<scenario>.json."""

    def __init__(self, name: str, sc: Scenario, played: Played, actor: str, starts: float, zones,
                 folder: str = TRUTH_DIR):
        self.starts, self.ends = starts, starts + played.seconds
        self.clock: list[tuple[float, float]] = []       # (simulator, real) pairs
        self.data = {
            "scenario": name, "about": sc.about, "who": sc.person, "actor": actor, "status": "running",
            "units": "metres north/east of take-off; *_sim = simulator seconds; "
                     "*_real = seconds since 1970 (null = not seen to happen)",
            "actions": [], "path": []}
        for step, t0, ss in played.parts:
            if step.action == GONE:
                continue
            pts = [(s.north, s.east) for s in ss]
            self.data["actions"].append({
                "who": sc.person, "action": step.action, "where": where(pts, zones),
                "from": [round(v, 2) for v in pts[0]], "to": [round(v, 2) for v in pts[-1]],
                "start_sim": round(starts + t0, 3), "end_sim": round(starts + t0 + ss[-1].t, 3)})
            for s in ss:
                self.data["path"].append([round(starts + t0 + s.t, 3), round(s.north, 2), round(s.east, 2)])
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, f"{time.strftime('%Y%m%d-%H%M%S')}_{name}_{actor}.json")

    def tick(self, sim: float, real: float) -> None:
        if self.clock and sim < self.clock[-1][0]:
            raise RuntimeError("the simulator was reset; this run's truth is no longer valid")
        self.clock.append((sim, real))

    def real_time(self, sim: float) -> float | None:
        """Real time of a simulator time, only between clock readings we took."""
        for (s0, r0), (s1, r1) in zip(self.clock, self.clock[1:]):
            if s0 <= sim <= s1:
                return r0 if s1 == s0 else r0 + (sim - s0) / (s1 - s0) * (r1 - r0)
        return None

    def save(self, status: str) -> None:
        d = self.data
        d["status"] = status
        for a in d["actions"]:
            for end in ("start", "end"):
                r = self.real_time(a[f"{end}_sim"])
                a[f"{end}_real"] = None if r is None else round(r, 2)
                a[f"{end}_local"] = _iso(r)
        if len(self.clock) > 1:
            (s0, r0), (s1, r1) = self.clock[0], self.clock[-1]
            d["sim_speed"] = round((s1 - s0) / max(r1 - r0, 1e-6), 3)
            d["clock"] = [[round(s, 2), round(r, 2)] for s, r in self.clock]
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f, indent=1)
        os.replace(tmp, self.path)


# ---------- running scenarios ----------

def usable(names) -> list[str]:
    """The scenarios whose animation files are all good; says what's missing."""
    good = []
    for n in names:
        problems = [p for p in map(clip_problem, sorted(SCENARIOS[n].clips())) if p]
        for p in problems:
            print(f"SKIPPED {n}: {p}")
        if not problems:
            good.append(n)
    return good


def play(names, zones, repeat: int = 1, forever: bool = False) -> int:
    """Start the scenarios together, wait for them, and save the truth.
    forever: keep going round, and write LOOPS rounds of truth."""
    names = usable(names)
    if not names:
        print("nothing to play")
        return 1
    now = sim_time()
    if now is None:
        print("Gazebo isn't answering; is the simulator running?")
        return 1
    runs = []
    for n in names:
        sc = SCENARIOS[n]
        if forever and stands_still(sc):        # one long stay, not many short ones
            sc = replace(sc, steps=[replace(s, seconds=s.seconds * LOOPS) for s in sc.steps])
        loop = forever and not stands_still(sc)
        played = lay_out(sc, LOOPS, gap=True) if loop else lay_out(sc, repeat)
        actor = f"{sc.person}_{int(now * 1000)}"
        now = sim_time() or now
        sdf = actor_sdf(actor, lay_out(sc, gap=True), now, loop=True) if loop else actor_sdf(actor, played, now)
        if not add_actor(sdf, actor):
            print(f"Gazebo refused to add {sc.person}")
            continue
        truth = Truth(n, sc, played, actor, now + LEAD_S, zones)
        truth.save("running")
        runs.append(truth)
        print(f"{sc.person}: {sc.about} ({'again and again' if forever else f'{played.seconds:.0f} simulator seconds'})")
    try:
        left = list(runs)
        while left:
            sim, real = sim_time(), time.time()
            if sim is None:
                raise RuntimeError("Gazebo stopped answering")
            for t in list(left):
                t.tick(sim, real)
                if sim > t.ends:
                    t.save("finished")
                    left.remove(t)
                    print(f"{t.data['who']} finished; truth saved to {os.path.relpath(t.path)}")
            time.sleep(0.5)
    except KeyboardInterrupt:
        for t in left:
            t.save("stopped watching")
        print("\nStopped watching. The people finish their scripts by themselves (Gazebo can't "
              "remove them); simulator times in sim/truth stay right.")
    except RuntimeError as e:
        for t in left:
            t.save(f"invalid: {e}")
        print(e)
        return 1
    return 0 if len(runs) == len(names) else 1
