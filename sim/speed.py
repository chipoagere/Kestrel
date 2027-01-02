#!/usr/bin/env python3
"""How fast the running simulator is: 100% means as fast as real life.

    python3 sim/speed.py

Says nothing, and fails, if the simulator's clock isn't moving.
"""
import re
import subprocess
import sys
import time


def clock() -> tuple[float, float]:
    """(simulator seconds, real seconds) right now."""
    out = subprocess.run(["gz", "topic", "-e", "-n", "1", "-t", "/stats"],
                         capture_output=True, text=True, timeout=8).stdout
    now = time.time()
    m = re.search(r"sim_time\s*\{([^}]*)\}", out)
    part = {k: int(v) for k, v in re.findall(r"\b(sec|nsec):\s*(\d+)", m.group(1))}
    return part.get("sec", 0) + part.get("nsec", 0) / 1e9, now


if __name__ == "__main__":
    try:
        s0, r0 = clock()
        time.sleep(6)
        s1, r1 = clock()
    except (subprocess.TimeoutExpired, AttributeError, FileNotFoundError):
        sys.exit(1)
    if s1 <= s0:
        sys.exit(1)
    print(f"{100 * (s1 - s0) / (r1 - r0):.0f}% of real time")
