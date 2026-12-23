"""jog.py and bench.py home against the filling module run on this PC (FORTE for Windows and the aseptic line's
Modbus simulator, as run_module.py runs them): jogs in mm and steps, points and a steps per mm measurement."""
from __future__ import annotations

import csv
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from conftest import free_port

DEPLOY = Path(__file__).resolve().parents[1]
ROOT = DEPLOY.parent
LINE = ROOT / "aseptic-line"
FORTE = ROOT / "forte-runtime" / "fbe" / "build" / "modules-win" / "output" / "bin" / "forte.exe"
ENV = {**os.environ, "PYTHONUTF8": "1"}


@pytest.fixture
def filling():
    if not FORTE.exists() or not LINE.exists():
        pytest.skip("needs FORTE for Windows (forte-runtime/build-modules.ps1) and the aseptic line beside")
    port = free_port()
    server = subprocess.Popen([sys.executable, "cell/sim/run_module.py", "cell/modules/filling.yaml",
                               "--mgmt-port", str(free_port()), "--opcua-port", str(port)],
                              cwd=LINE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=ENV)
    try:
        assert "Filling: FORTE management" in server.stdout.readline()
        threading.Thread(target=server.stdout.read, daemon=True).start()     # its axis every second
        yield port
    finally:                                    # with its FORTE: terminate would leave that running on Windows
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(server.pid)], capture_output=True)
        else:
            server.terminate()
        server.wait(10)


def run(script: str, port: int, *args: str) -> str:
    done = subprocess.run([sys.executable, str(DEPLOY / script), *args, "--host", "127.0.0.1", "--port", str(port)],
                          capture_output=True, text=True, timeout=120, env=ENV)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def test_the_axis_is_jogged_its_points_noted_and_its_steps_per_mm_measured(filling, tmp_path):
    assert "OK: Reset" in run("bench.py", filling, "home")
    out = run("jog.py", filling, "--out", str(tmp_path), "--do",
              "+10; mark Fill top; +800s; mark Nest; zero; +20; measured 19.5; to 61; home")
    assert "160 steps per mm at 2000 steps/s" in out
    assert "10.00 mm =   1600 steps" in out and "15.00 mm =   2400 steps" in out
    assert "164.10 steps per mm" in out and "12.187 mm/s" in out
    assert "refused: 61.00 mm" in out
    assert "OK: Home" in out
    rows = list(csv.DictReader((tmp_path / "axis-Filling.csv").open(encoding="utf-8")))
    assert [(r["kind"], r["name"], r["steps"]) for r in rows] == [
        ("point", "Fill", "1600"), ("point", "Nest", "2400"), ("measurement", "steps_per_mm", "3200")]
    assert rows[0]["note"] == "top" and rows[2]["steps_per_mm"] == "164.10"
