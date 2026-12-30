"""jog.py and bench.py home against the filling module run on this PC (FORTE for Windows and the aseptic line's
Modbus simulator, as run_module.py runs them): jogs in mm and steps, points and a steps per mm measurement."""
from __future__ import annotations

import argparse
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


def test_the_axis_is_jogged_with_the_arrow_keys(filling, tmp_path, monkeypatch, capsys):
    """Steps of 1, 5 and 10 mm, never past either end; q with the head down asks once more, h brings it home first."""
    run("bench.py", filling, "home")
    monkeypatch.syspath_prepend(str(DEPLOY))
    import jog
    args = argparse.Namespace(spec=jog.SPECS / "filling.yaml", target="pi", host="127.0.0.1", user=None, port=filling)
    bench = jog.Bench(args)
    axis, seen = jog.Jog(bench, tmp_path), []
    keys = iter(["down", "right", "down", "m", "up", "up", "right", *["down"] * 7, "q", "h", "q"])

    def key():
        seen.append(round(axis.position(), 1))
        return next(keys)
    try:
        bench.ua.call("Occupation/Occupy", jog.SESSION)
        axis.ready()
        jog.by_keys(axis, key, lambda prompt: "Rim")
    finally:
        bench.ua.call("Occupation/Release", jog.SESSION)
        bench.ua.close()
    assert next(keys, None) is None
    assert seen == pytest.approx([0, 1, 1, 6, 6, 1, 0, 0, 10, 20, 30, 40, 50, 60, 60, 60, 0], abs=0.3)
    assert "still 60.0 mm down" in capsys.readouterr().out
    assert [r["name"] for r in csv.DictReader((tmp_path / "axis-Filling.csv").open(encoding="utf-8"))] == ["Rim"]


def test_a_module_that_is_not_there_is_refused():
    done = subprocess.run([sys.executable, str(DEPLOY / "jog.py"), "Fillin"], capture_output=True, text=True, timeout=60, env=ENV)
    assert done.returncode and "no module Fillin: capping, filling, stoppering, stoppering2" in done.stderr
