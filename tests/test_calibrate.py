"""calibrate.py: the frames' arithmetic, the robot's base fitted from touches, the records, and a shuttle
moved and jogged on the planar controller's simulated table."""
from __future__ import annotations

import asyncio
import csv
import math
from pathlib import Path
import random
import socket
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calibrate  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CONTROLLER = ROOT / "planar-controller"


def test_a_point_goes_to_the_table_and_back():
    """Filling on the west side (yaw 0) and Stoppering2 on the north (yaw -90), as register.py places them."""
    west, north = {"x": -240.0, "y": 240.0, "yaw": 0.0}, {"x": 0.0, "y": 1200.0, "yaw": -90.0}
    assert calibrate.to_table(west, (300.0, 120.0)) == pytest.approx((60.0, 360.0))
    assert calibrate.to_table(north, (300.0, 120.0)) == pytest.approx((120.0, 900.0))
    for base in (west, north, {"x": 845.0, "y": -125.0, "yaw": 90.0}):
        assert calibrate.to_base(base, calibrate.to_table(base, (245.0, -245.0))) == pytest.approx((245.0, -245.0))


def test_the_robots_base_is_fitted_from_its_touches():
    """KUKA1 at (-125, -125), turned 90°, its base 30 mm below the table's top: four touches of a shuttle's
    mark, read with 0.2 mm of noise, give it back within a few tenths."""
    truth = {"x": -125.0, "y": -125.0, "yaw": 90.0}
    rng = random.Random(1)
    pairs = []
    for table in [(60.0, 60.0), (300.0, 60.0), (60.0, 300.0), (180.0, 180.0)]:
        x, y = calibrate.to_base(truth, table)
        pairs.append(((x + rng.gauss(0, 0.2), y + rng.gauss(0, 0.2), 50.0 + rng.gauss(0, 0.2)), (*table, 20.0)))
    base = calibrate.fit_base(pairs)
    assert base["x"] == pytest.approx(-125.0, abs=0.5) and base["y"] == pytest.approx(-125.0, abs=0.5)
    assert base["yaw"] == pytest.approx(90.0, abs=0.2) and base["z"] == pytest.approx(-30.0, abs=0.3)
    assert max(base["residuals"]) < 1.0
    kuka = calibrate.kuka_base_of_table(base)   # the table's origin, seen from the robot
    assert math.dist(calibrate.to_table(base, (kuka["X"], kuka["Y"])), (0.0, 0.0)) < 0.01
    assert kuka["A"] == pytest.approx(-base["yaw"], abs=1e-3)
    with pytest.raises(ValueError):
        calibrate.fit_base(pairs[:1])


def test_krl_poses_are_read():
    pose = calibrate.parse_pose("{E6POS: X 312.5, Y -40.25, Z 1.2E+02, A -90.0, B 0.0, C 180.0, S 6, T 27, E1 0.0}")
    assert pose == {"X": 312.5, "Y": -40.25, "Z": 120.0, "A": -90.0, "B": 0.0, "C": 180.0}
    assert calibrate.parse_pose("{FRAME: X 0.0, Y 0.0, Z 0.0, A 0.0, B 0.0, C 0.0}")["A"] == 0.0


def test_a_point_is_recorded_in_the_modules_frame(tmp_path, monkeypatch, capsys):
    """The shuttle under Filling's needle at (62, 358) on the table, Filling's base where Port19 puts it."""
    monkeypatch.setattr(calibrate, "base_of", lambda module, spec: {"x": -240.0, "y": 240.0, "yaw": 0.0})
    assert calibrate.main(["--out", str(tmp_path), "point", "Filling", "--at", "62", "358", "--z", "61.5", "--axis", "37.5"]) == 0
    assert "X 302.0  Y 118.0  Z 61.5" in capsys.readouterr().out
    with (tmp_path / "points.csv").open(encoding="utf-8") as f:
        (row,) = list(csv.DictReader(f))
    assert row["module"] == "Filling" and row["point"] == "Fill" and float(row["x"]) == 302.0 and row["axis_mm"] == "37.5"


class FakeBridge:
    def __init__(self, values):
        self.values = values

    def read(self, name):
        return self.values[name]

    def close(self):
        pass


def test_a_touch_is_recorded_and_the_base_fitted(tmp_path, monkeypatch, capsys):
    """Touches read over a stand-in for the C3 Bridge; a base other than the null frame is warned of."""
    truth = {"x": 845.0, "y": -125.0, "yaw": 90.0}
    marks = [(600.0, 60.0), (600.0, 300.0), (420.0, 120.0)]
    reads = iter(marks)

    def bridge(robot):
        x, y = calibrate.to_base(truth, next(reads))
        return FakeBridge({"$POS_ACT": f"{{E6POS: X {x:.3f}, Y {y:.3f}, Z 45.0, A 0.0, B 0.0, C 0.0}}",
                           "$BASE": "{FRAME: X 0.0, Y 0.0, Z 0.0, A 0.0, B 0.0, C 0.0}"})
    monkeypatch.setattr(calibrate, "c3", bridge)
    for x, y in marks:
        calibrate.main(["--out", str(tmp_path), "robot", "touch", "KUKA4", "--at", str(x), str(y), "--top", "20"])
    assert "warning" not in capsys.readouterr().out
    assert calibrate.main(["--out", str(tmp_path), "robot", "fit", "KUKA4"]) == 0
    out = capsys.readouterr().out
    assert "X 845.0  Y -125.0  Z -25.0  yaw 90.00" in out
    assert "X 115.0  Y 115.0  yaw 0.00" in out           # in the unloading module's frame, as aas-model has it


def test_each_robot_stands_in_its_modules_square():
    """The three robots' bases on the table in the frames of the modules that places.yaml fixes."""
    for robot, at, frame in (("KUKA1", (-125.0, -125.0, 90.0), (115.0, 125.0)), ("KUKA4", (845.0, -125.0, 90.0), (115.0, 115.0)),
                             ("KUKA5", (845.0, 1085.0, -90.0), (115.0, 125.0))):
        found = calibrate.in_module(robot, dict(zip(("x", "y", "yaw"), at)))
        assert (found["x"], found["y"], found["yaw"]) == pytest.approx((*frame, 0.0))
    assert calibrate.in_module("KUKA9", {"x": 0.0, "y": 0.0, "yaw": 0.0}) is None


def test_the_robots_points_lie_over_their_corners_flyways():
    """The points of the robot modules' specs, from the bases places.yaml gives: the two are changed together."""
    from register import fixed_places
    for module, at in (("Loading", (120.0, 120.0)), ("Unloading", (600.0, 120.0)), ("Rejecting", (600.0, 840.0))):
        (point,) = calibrate.spec_of(module)[1].points.values()
        assert calibrate.to_table(fixed_places()[module]["pose"], (point.location.x, point.location.y)) == pytest.approx(at)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_a_shuttle_is_moved_and_jogged_on_the_simulated_table():
    """The planar controller on its simulated driver: the table brought to Execute, then shuttle 1 sent to
    (300, 60) and jogged 0.5 mm in X, as `calibrate.py shuttle 1 --jog` does."""
    if not (CONTROLLER / "planar").is_dir():
        pytest.skip("needs the planar controller beside this repository")
    sys.path[:0] = [str(CONTROLLER)]
    try:
        from asyncua import Client, ua
        from planar.layout import Layout
        from planar.modules import PlanarController
        from planar.opcua_server import OpcUaServer
        from planar.sim_driver import SimDriver
    finally:
        del sys.path[0]
    sim = SimDriver(Layout(cols=4, rows=3, holes=frozenset({(2, 1)})), {1: (0.06, 0.06, 0.0), 2: (0.90, 0.66, 0.0)})
    ctl = PlanarController(sim, [1, 2])
    ctl.coordinator.on_tick.insert(0, lambda: sim.advance(time.monotonic()))
    endpoint = f"opc.tcp://127.0.0.1:{free_port()}/"
    server = OpcUaServer(ctl, endpoint)

    async def to_execute():
        async with Client(endpoint) as client:
            ns = await client.get_namespace_index(calibrate.NS)
            table = await client.nodes.objects.get_child([f"{ns}:PlanarTable", f"{ns}:Module"])
            state = await client.nodes.objects.get_child([f"{ns}:PlanarTable", f"{ns}:Module", f"{ns}:State"])
            empty = ua.Variant("", ua.VariantType.String)
            await table.call_method(f"{ns}:Reset", empty)
            while await state.read_value() != 4:
                await asyncio.sleep(0.05)
            await table.call_method(f"{ns}:Start", empty)
            while await state.read_value() != 6:
                await asyncio.sleep(0.05)

    def steps(at):
        at = yield (300.0, 60.0, at[2])
        at = yield (at[0] + 0.5, at[1], at[2])
        yield None

    async def work():
        await server.init()
        ctl.start()
        serving = asyncio.create_task(server.run())
        try:
            await asyncio.sleep(0.5)
            await asyncio.wait_for(to_execute(), 30)
            return await asyncio.wait_for(calibrate._shuttle(endpoint, 1, steps), 60)
        finally:
            serving.cancel()
            await asyncio.gather(serving, return_exceptions=True)

    try:
        x, y, _ = asyncio.run(work())
    finally:
        ctl.shutdown()
    assert (x, y) == pytest.approx((300.5, 60.0), abs=0.05)
