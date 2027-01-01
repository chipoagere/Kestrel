"""sim/free_ports.sh: closes our own leftovers, never somebody else's program."""
import os
import shutil
import socket
import subprocess
import sys
import time

import pytest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "sim", "free_ports.sh")
pytestmark = pytest.mark.skipif(not shutil.which("ss"), reason="needs ss (Linux)")
HOLD = """import signal, socket, subprocess, sys, time
if sys.argv[2] == "stubborn": signal.signal(signal.SIGTERM, signal.SIG_IGN)
s = socket.socket(); s.bind(("127.0.0.1", int(sys.argv[1]))); s.listen()
c = subprocess.Popen(["sleep", "60"]); print(c.pid, flush=True); time.sleep(60)
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def hold(tmp_path, name, manner="polite"):
    (tmp_path / name).write_text(HOLD)
    port = free_port()
    p = subprocess.Popen([sys.executable, str(tmp_path / name), str(port), manner], stdout=subprocess.PIPE, text=True)
    return p, port, int(p.stdout.readline())


def run(*ports):
    return subprocess.run([SCRIPT, *map(str, ports)], capture_output=True, text=True, timeout=30)


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except FileNotFoundError:
        return False


@pytest.mark.parametrize("manner", ["polite", "stubborn"])
def test_leftover_mavproxy_and_its_windows_are_closed(tmp_path, manner):
    p, port, child = hold(tmp_path, "mavproxy.py", manner)
    try:
        r = run(port)
        assert r.returncode == 0 and str(port) in r.stdout
        assert p.wait(timeout=5) is not None
        time.sleep(0.2)
        assert not alive(child)
    finally:
        p.kill()


def test_another_program_is_named_and_left_alone(tmp_path):
    p, port, child = hold(tmp_path, "something_else.py")
    try:
        r = run(port)
        assert r.returncode == 1 and "something_else.py" in r.stdout
        assert p.poll() is None and alive(child)
    finally:
        p.kill()
        os.kill(child, 9)


def test_free_ports_are_silent():
    r = run(free_port())
    assert (r.returncode, r.stdout) == (0, "")
