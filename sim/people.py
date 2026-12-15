#!/usr/bin/env python3
"""
Put test people into the running Gazebo world (iris_runway) for the
scenario in sim/kestrel_sim.yaml. See docs/SIM_TEST.md.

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
    "worker": (12, 8),      # inside work area "pit"
    "intruder": (32, 32),   # inside restricted zone "fuel store"
    "walker": (65, 15),     # outside the north fence (fence at north = 40)
}
WALK_TO = (43, 15)          # stops 3 m outside the fence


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


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["spawn", "walk", "clear"])
    p.add_argument("--model", default=os.path.expanduser("~/models/person/model.sdf"),
                   help="person model.sdf (default: ~/models/person/model.sdf)")
    p.add_argument("--speed", type=float, default=1.2, help="walk speed m/s (1.2 walk, 4 run)")
    a = p.parse_args()
    if a.action == "spawn":
        spawn(a.model)
    elif a.action == "walk":
        walk(a.speed)
    else:
        clear()


if __name__ == "__main__":
    main()
