#!/usr/bin/env python3
"""
Put test people into the running Gazebo world (iris_runway) for the
scenario in sim/kestrel_sim.yaml. See docs/SIM_TEST.md.

Animated people, who also leave a record of the truth in sim/truth/:

    python3 sim/people.py play worker pace   # these two, at the same time
    python3 sim/people.py play all --repeat 5
    python3 sim/people.py play all --forever
    python3 sim/people.py list               # scenarios, and any missing files
    python3 sim/people.py download           # fetch the walking person (once)

The old still figures, as a fallback:

    python3 sim/people.py spawn              # worker, intruder, walker
    python3 sim/people.py walk               # walker heads for the north fence
    python3 sim/people.py walk --speed 4     # ...running
    python3 sim/people.py clear              # remove them all

Uses the `gz service` command line, so it needs no extra Python packages.
"""
import argparse
import math
import os
import subprocess
import sys
import time

WORLD = "iris_runway"

# Positions as (north, east) metres from the drone's take-off point, the
# same frame as config.yaml. These match the zones in sim/kestrel_sim.yaml.
PEOPLE = {
    "worker": (8, 4),       # inside work area "pit"
    "intruder": (28, 36),   # inside restricted zone "fuel store"
    "walker": (57, 20),     # outside the north fence (fence at north = 32)
}
WALK_TO = (35, 20)          # stops 3 m outside the fence


def gazebo_xy(north: float, east: float) -> tuple[float, float]:
    # This world is ENU (see gazeboXYZToNED in the drone model): Gazebo x is
    # east and y is north. The drone spawns at Gazebo (0, 0) = home.
    return east, north


def gz(service: str, reqtype: str, req: str, timeout_ms: int = 3000) -> bool:
    cmd = ["gz", "service", "-s", f"/world/{WORLD}/{service}", "--reqtype", reqtype,
           "--reptype", "gz.msgs.Boolean", "--timeout", str(timeout_ms), "--req", req]
    r = subprocess.run(cmd, capture_output=True, text=True)
    ok = r.returncode == 0 and "true" in r.stdout
    if not ok:
        print(f"  gz {service} failed: {(r.stdout + r.stderr).strip() or 'no reply (is Gazebo running?)'}")
    return ok


def spawn(model_sdf: str) -> None:
    if not os.path.exists(model_sdf):
        sys.exit(f"Person model not found: {model_sdf} (use --model)")
    for name, (n, e) in PEOPLE.items():
        x, y = gazebo_xy(n, e)
        req = (f'sdf_filename: "{model_sdf}" name: "{name}" '
               f'pose: {{position: {{x: {x}, y: {y}, z: 0}}}}')
        if gz("create", "gz.msgs.EntityFactory", req):
            print(f"spawned {name} at north {n}, east {e}")


def set_position(name: str, n: float, e: float) -> bool:
    x, y = gazebo_xy(n, e)
    # Face the direction of travel (south = towards the fence): yaw -90 deg
    # in ENU. Quaternion for a pure yaw: (cos(y/2), 0, 0, sin(y/2)).
    yaw = math.radians(-90)
    return gz("set_pose", "gz.msgs.Pose",
              f'name: "{name}" position: {{x: {x}, y: {y}, z: 0}} '
              f'orientation: {{w: {math.cos(yaw / 2)}, z: {math.sin(yaw / 2)}}}', 1000)


def walk(speed: float) -> None:
    start, end = PEOPLE["walker"], WALK_TO
    dist = math.dist(start, end)
    steps = max(1, int(dist / speed * 4))   # 4 updates per second
    print(f"walker: {dist:.0f} m towards the fence at {speed} m/s")
    for i in range(steps + 1):
        f = i / steps
        if not set_position("walker", start[0] + f * (end[0] - start[0]),
                            start[1] + f * (end[1] - start[1])):
            sys.exit("could not move walker; did you run 'spawn' first?")
        time.sleep(0.25)
    print("walker stopped at the fence")


def clear() -> None:
    for name in PEOPLE:
        if gz("remove", "gz.msgs.Entity", f'name: "{name}" type: MODEL'):
            print(f"removed {name}")


FUEL_ZIPS = [f"https://{host}/1.0/Mingfei/models/actor/1/actor.zip"
             for host in ("fuel.gazebosim.org", "fuel.ignitionrobotics.org")]   # new name, old name
FUEL_FILES = {"walk.dae": "49af0df3a319d1cb8ca2cebf02dbd00f625e5d5bec820bc5e109925b18b65c6e",
              "run.dae": "3093a752f59a9badba69d65dd8a4e4849b2a558dadd4764b6de137151453cfc6",
              "stand.dae": "ba1e23e637389ab10dfb029ebf9e5bef9771562a15cf0ff444b88e27043989be"}


def download(folder: str = os.path.expanduser("~/models/actor/meshes")) -> int:
    """Fetch the animated person ("actor" by Mingfei, CC BY 4.0) from Gazebo Fuel."""
    import hashlib
    import io
    import urllib.request
    import zipfile
    if all(os.path.exists(os.path.join(folder, f)) for f in FUEL_FILES):
        return 0
    for url in FUEL_ZIPS:
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                z = zipfile.ZipFile(io.BytesIO(r.read()))
            files = {f: z.read(f"meshes/{f}") for f in FUEL_FILES}
        except (OSError, KeyError, zipfile.BadZipFile) as e:
            print(f"{url}: {e}")
            continue
        if any(hashlib.sha256(files[f]).hexdigest() != h for f, h in FUEL_FILES.items()):
            print(f"{url}: not the files we expect; not using them")
            continue
        os.makedirs(folder, exist_ok=True)
        for f, data in files.items():
            with open(os.path.join(folder, f), "wb") as out:
                out.write(data)
        print(f"animated person saved to {folder}")
        return 0
    print("could not download the animated person; the still figures work without it")
    return 1


def animated(a) -> int:
    # Imported here so the still figures keep working without PyYAML or numpy.
    import animated as anim
    from kestrel_core import config
    if a.action == "list":
        for name, sc in anim.SCENARIOS.items():
            problems = [p for p in map(anim.clip_problem, sorted(sc.clips())) if p]
            print(f"{name:8} {sc.about}" + "".join(f"\n         NOT READY: {p}" for p in problems))
        return 0
    names = list(anim.SCENARIOS) if a.names in ([], ["all"]) else a.names
    unknown = [n for n in names if n not in anim.SCENARIOS]
    if unknown:
        print(f"unknown scenario: {', '.join(unknown)} (choose from {', '.join(anim.SCENARIOS)})")
        return 2
    here = os.path.dirname(os.path.abspath(__file__))
    zones = config.load(os.path.join(here, "kestrel_sim.yaml")).zones
    return anim.play(names, zones, a.repeat, a.forever)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["play", "list", "download", "spawn", "walk", "clear"])
    p.add_argument("names", nargs="*", help="scenarios for 'play' (default: all)")
    p.add_argument("--repeat", type=int, default=1, help="play each scenario this many times in a row")
    p.add_argument("--forever", action="store_true", help="keep going round (much lighter than a big --repeat)")
    p.add_argument("--model", default=os.path.expanduser("~/models/person/model.sdf"),
                   help="person model.sdf (default: ~/models/person/model.sdf)")
    p.add_argument("--speed", type=float, default=1.2, help="walk speed m/s (1.2 walk, 4 run)")
    a = p.parse_args()
    if a.repeat < 1:
        p.error("--repeat must be 1 or more")
    if a.action == "download":
        sys.exit(download())
    if a.action in ("play", "list"):
        sys.exit(animated(a))
    if a.action == "spawn":
        spawn(a.model)
    elif a.action == "walk":
        walk(a.speed)
    else:
        clear()


if __name__ == "__main__":
    main()
