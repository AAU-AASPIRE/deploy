"""robotbench.py against the loading module run by modpy on this PC, its robot and gripper simulated: status,
Reset (the robot home), a job, the whole Loading skill."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import pytest

DEPLOY = Path(__file__).resolve().parents[1]
ROOT = DEPLOY.parent
SPEC = ROOT / "aseptic-line" / "cell" / "modules" / "python" / "loading.yaml"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def loading(request):
    """The module's port; its robot 20 times as quick, or as a test asks (``indirect``)."""
    if not SPEC.exists():
        pytest.skip("needs the aseptic line beside this repository")
    port = free_port()
    server = subprocess.Popen([sys.executable, "-m", "modpy", "serve", str(SPEC), "--port", str(port),
                               "--speed", getattr(request, "param", "20")],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.2)
    time.sleep(1.0)
    try:
        yield port
    finally:
        server.terminate()
        server.wait(10)


def bench(port: int, *args: str) -> str:
    done = subprocess.run([sys.executable, str(DEPLOY / "robotbench.py"), *args, "--host", "127.0.0.1", "--port", str(port)],
                          capture_output=True, text=True, timeout=120, env={**os.environ, "PYTHONUTF8": "1"})
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def test_a_robot_module_is_reset_and_runs_its_skills(loading):
    assert "Loading: Stopped" in bench(loading, "status", "Loading")
    assert "OK: Idle, the robot home" in bench(loading, "reset", "Loading")
    assert "OK: Home Succeeded" in bench(loading, "skill", "Loading", "Home")
    out = bench(loading, "skill", "Loading", "Loading")
    assert "OK: Loading Succeeded" in out, out


@pytest.mark.parametrize("loading", ["1"], indirect=True)
def test_a_skill_past_its_limit_is_stopped_while_it_runs(loading):
    """Its Start is answered only when the run has ended: the limit, and Ctrl-C, have to hold before that."""
    bench(loading, "reset", "Loading")
    out = bench(loading, "skill", "Loading", "Loading", "--limit", "1.5")
    assert "Loading not done within 2 s: Stop" in out and "Module/Stop -> [True, 0]" in out, out
    assert "Loading: Stopp" in bench(loading, "status", "Loading")
