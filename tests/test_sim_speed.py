"""The simulator's speed settings have to agree with each other."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*path):
    with open(os.path.join(ROOT, *path)) as f:
        return f.read()


def test_arducopter_will_arm_with_these_physics_steps():
    """Its own check: motion readings at least 1.8 times the loop rate."""
    step = float(re.search(r"<max_step_size>([\d.]+)<", read("sim", "worlds", "kestrel_site.sdf"))[1])
    loop = float(re.search(r"^SCHED_LOOP_RATE (\d+)", read("sim", "fast_sim.parm"), re.M)[1])
    assert 1 / step >= 1.8 * loop
    assert "sim/fast_sim.parm" in read("start_sim.sh")
