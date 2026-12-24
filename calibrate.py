"""Calibration at the lab (aaspire-internal calibration.md and plan-points-and-teaching.md): a module's
processing point found with a shuttle, a robot's base found by touching a shuttle with its TCP, and the
robots' variables read back. Every value it measures is appended to a CSV in ``--out`` (default
``calibration/``), so a session can be checked and repeated afterwards.

    python calibrate.py where Filling                          # the module's base and its point on the table now
    python calibrate.py shuttle 1 --to 300 360                 # move shuttle 1 there (the planar controller)
    python calibrate.py shuttle 1 --jog                        # step it: "x 0.5", "y -1", "go 300 360", "q"
    python calibrate.py point Filling --xbot 1 --z 62.5        # the point in the module's frame, from shuttle 1
    python calibrate.py robot read KUKA1 '$POS_ACT' '$BASE'    # read-only, over the C3 Bridge
    python calibrate.py robot touch KUKA1 --xbot 1 --top 20    # the robot's TCP on the mark of shuttle 1
    python calibrate.py robot fit KUKA1                        # its base in the table's frame, from its touches

Frames: a module's base is its back right corner, turned with it (X towards the table); its points are
translations from it. Its base comes from its module service (``/position``, written by register.py), so
the module must be placed before its point is measured. Z is the height above TableBase (the table's
top), in the module's frame and the table's alike.

Moves: ``shuttle`` occupies the shuttle and runs its MoveToPosition skill on the planar controller
(``--planar``, default ``$PLANAR_URL`` or opc.tcp://localhost:4840/), whose table must be in Execute. A jog
step is at most 20 mm. Nothing here writes to a robot: ``robot`` only reads.
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import urllib.request

ROBOTS = {   # the C3 Bridge of each KUKA (aaspire-internal lab-network.md)
    "KUKA1": ("172.20.100.15", 7001),
    "KUKA4": ("172.20.100.14", 7001),
    "KUKA5": ("172.20.100.16", 7000),
}
SERVER = "172.20.100.172"          # the research server, where the robot modules' service is
JOG_LIMIT = 20.0                   # mm, one jog step at most
ENDED = (3, 4, 5)                  # a skill's Succeeded, Failed, Aborted
MOVE_LIMIT = 60.0                  # s, a move of the shuttle: longer than any on the table
NS = "urn:aau:smartproductionlab:planar"


# ---- frames -------------------------------------------------------------------------------------------

def to_table(base: dict, point: tuple[float, float]) -> tuple[float, float]:
    """A point given in a base (x, y, yaw in degrees, in the table's frame) in the table's frame."""
    c, s = math.cos(math.radians(base["yaw"])), math.sin(math.radians(base["yaw"]))
    x, y = point
    return base["x"] + c * x - s * y, base["y"] + s * x + c * y


def to_base(base: dict, point: tuple[float, float]) -> tuple[float, float]:
    """A point of the table's frame in a base (the inverse of to_table)."""
    c, s = math.cos(math.radians(base["yaw"])), math.sin(math.radians(base["yaw"]))
    dx, dy = point[0] - base["x"], point[1] - base["y"]
    return c * dx + s * dy, -s * dx + c * dy


def in_module(robot: str, base: dict) -> dict | None:
    """A robot's base (x, y, yaw in the table's frame) in the frame of the module built around it, its RobotBase:
    the module's base is where places.yaml fixes it. None: no module there names the robot."""
    from register import fixed_places
    module = next((m["pose"] for m in fixed_places().values() if m["robot"] == robot), None)
    if module is None:
        return None
    x, y = to_base(module, (base["x"], base["y"]))
    return {"x": x, "y": y, "yaw": (base["yaw"] - module["yaw"] + 180.0) % 360.0 - 180.0}


def fit_base(pairs: list[tuple[tuple[float, float, float], tuple[float, float, float]]]) -> dict:
    """The robot's base in the table's frame from touches: each pair is the TCP in the robot's base
    (x, y, z) and the same place in the table's frame. A rigid fit in the plane (least squares, the
    robot standing upright), the height as the mean difference; with each touch's residual (mm)."""
    if len(pairs) < 2:
        raise ValueError("at least two touches, apart, are needed (better four)")
    n = len(pairs)
    rx = sum(r[0] for r, _ in pairs) / n; ry = sum(r[1] for r, _ in pairs) / n
    tx = sum(t[0] for _, t in pairs) / n; ty = sum(t[1] for _, t in pairs) / n
    sxx = sum((r[0] - rx) * (t[0] - tx) + (r[1] - ry) * (t[1] - ty) for r, t in pairs)
    sxy = sum((r[0] - rx) * (t[1] - ty) - (r[1] - ry) * (t[0] - tx) for r, t in pairs)
    if abs(sxx) < 1e-9 and abs(sxy) < 1e-9:
        raise ValueError("the touches are all in one place: touch the mark at places apart")
    yaw = math.atan2(sxy, sxx)
    c, s = math.cos(yaw), math.sin(yaw)
    base = {"x": tx - (c * rx - s * ry), "y": ty - (s * rx + c * ry), "yaw": math.degrees(yaw),
            "z": sum(t[2] - r[2] for r, t in pairs) / n}
    base["residuals"] = [round(math.dist(to_table(base, r[:2]), t[:2]), 2) for r, t in pairs]
    return base


def kuka_base_of_table(base: dict) -> dict:
    """The table's frame as a KUKA base (X, Y, Z, A in the robot's base), to enter on the smartPAD so that
    points are taught in the table's coordinates: the inverse of the robot's base in the table's frame."""
    x, y = to_base(base, (0.0, 0.0))
    return {"X": round(x, 2), "Y": round(y, 2), "Z": round(-base["z"], 2), "A": round(-base["yaw"], 3), "B": 0.0, "C": 0.0}


E6POS = re.compile(r"\b([XYZABC])\s+(-?[\d.]+(?:E[-+]?\d+)?)", re.IGNORECASE)


def parse_pose(text: str) -> dict:
    """KRL's {E6POS: X 1.0, Y 2.0, ...} or {FRAME: ...} as a dict of floats (X Y Z A B C)."""
    return {k.upper(): float(v) for k, v in E6POS.findall(text)}


# ---- where things are ------------------------------------------------------------------------------------

def spec_of(module: str):
    """The module's spec, by its module name (Filling, Stoppering2, Loading, ...)."""
    from modgen import SPECS, load
    for path in [*sorted(SPECS.glob("*.yaml")), *sorted((SPECS / "python").glob("*.yaml")),
                 *sorted((SPECS / "planned").glob("*.yaml"))]:
        spec = load(path)
        if spec.module == module:
            return path, spec
    raise SystemExit(f"no spec names the module {module}")


def service_url(module: str, spec) -> str:
    """Where the module's service answers: on its Pi, or on the server for the modules run there."""
    pi = spec.targets.get("pi")
    if "lab" in spec.targets or pi is None or not re.match(r"\d+\.\d+\.\d+\.\d+$", pi.host or ""):
        return f"http://{SERVER}:8000/modules/{module}"
    return f"http://{pi.host}:8000"


def base_of(module: str, spec) -> dict:
    """The module's base in the table's frame, as register.py wrote it to its service."""
    url = service_url(module, spec) + "/position"
    try:
        with urllib.request.urlopen(url, timeout=5) as answer:
            pose = json.load(answer)["pose"]
    except Exception as e:  # noqa: BLE001 - say what failed and stop
        raise SystemExit(f"{module}: no place from {url} ({e}); is it placed (register.py)?")
    return {"x": float(pose["x"]), "y": float(pose["y"]), "yaw": float(pose.get("yaw", 0.0))}


def record(out: Path, name: str, row: dict) -> Path:
    """Append a row (with the time) to out/name.csv."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{name}.csv"
    row = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **row}
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        if new:
            writer.writeheader()
        writer.writerow(row)
    return path


# ---- the shuttle ----------------------------------------------------------------------------------------

async def _shuttle(url: str, xbot: int, moves, session: str = "calibrate") -> tuple[float, float, float]:
    """Occupy shuttle ``xbot``, make each move the iterator ``moves`` yields (absolute x, y, rz, given the
    pose it is at) until it yields None, release it; the pose it ended at."""
    import asyncio

    from asyncua import Client, ua

    async with Client(url) as client:
        ns = await client.get_namespace_index(NS)

        async def node(*path):
            return await client.nodes.objects.get_child([f"{ns}:{name}" for name in path])

        async def pose():
            return tuple([float(await (await node(f"PlanarShuttle{xbot}", "Equipment", "Xbot", a)).read_value())
                          for a in ("X", "Y", "Rz")])

        def text(value):
            return ua.Variant(value, ua.VariantType.String)

        def number(value):
            return ua.Variant(float(value), ua.VariantType.Double)

        state = await (await node("PlanarTable", "Module", "State")).read_value()
        if state != 6:
            raise SystemExit(f"the table is not in Execute (state {state}): Reset and Start it first")
        occupation = await node(f"PlanarShuttle{xbot}", "Occupation")
        skill = await node(f"PlanarShuttle{xbot}", "Skills", "MoveToPosition")
        accepted, error = await occupation.call_method(f"{ns}:Occupy", text(session))
        if not accepted:
            raise SystemExit(f"shuttle {xbot} not occupied (error {error}): someone else holds it")
        try:
            at = await pose()
            gen = moves(at)
            target = next(gen)
            while target is not None:
                x, y, rz = target
                accepted, error = await skill.call_method(f"{ns}:Start", text(session), number(x), number(y), number(rz))
                if not accepted:
                    print(f"refused (error {error})")
                else:
                    # Start is allowed from Succeeded and Failed (no Reset): wait for the move to begin, so the
                    # last move's Succeeded is not taken for this one's, then for it to end
                    state_node = await node(f"PlanarShuttle{xbot}", "Skills", "MoveToPosition", "State")
                    for _ in range(40):
                        if await state_node.read_value() not in ENDED:
                            break
                        await asyncio.sleep(0.025)
                    waited = time.monotonic() + MOVE_LIMIT
                    while (state := await state_node.read_value()) not in ENDED:
                        if time.monotonic() > waited:
                            raise SystemExit(f"shuttle {xbot}'s move has not ended in {MOVE_LIMIT:.0f} s: look at the table")
                        await asyncio.sleep(0.05)
                    if state != 3:
                        print("the move failed:", await (await node(f"PlanarShuttle{xbot}", "Skills", "MoveToPosition", "ErrorID")).read_value())
                at = await pose()
                target = gen.send(at)
        finally:
            await occupation.call_method(f"{ns}:Release", text(session))
        return at


def shuttle_pose(url: str, xbot: int) -> tuple[float, float, float]:
    """Where shuttle ``xbot`` is (mm, mm, degrees), without occupying it."""
    import asyncio

    from asyncua import Client

    async def read():
        async with Client(url) as client:
            ns = await client.get_namespace_index(NS)
            values = []
            for a in ("X", "Y", "Rz"):
                n = await client.nodes.objects.get_child([f"{ns}:{p}" for p in (f"PlanarShuttle{xbot}", "Equipment", "Xbot", a)])
                values.append(float(await n.read_value()))
            return tuple(values)
    return asyncio.run(read())


def jog_steps(at):
    """The moves a person types: x/y/r steps, go x y [rz], q."""
    while True:
        print(f"shuttle at X {at[0]:.2f}  Y {at[1]:.2f}  Rz {at[2]:.1f}")
        line = input("x|y|r <step> · go <x> <y> [rz] · q > ").split()
        if not line:
            continue
        if line[0] == "q":
            yield None
            return
        try:
            if line[0] in ("x", "y", "r") and len(line) == 2:
                step = float(line[1])
                if line[0] != "r" and abs(step) > JOG_LIMIT:
                    print(f"a step is at most {JOG_LIMIT} mm; use go for a longer move")
                    continue
                x, y, rz = at
                at = yield (x + step, y, rz) if line[0] == "x" else (x, y + step, rz) if line[0] == "y" else (x, y, rz + step)
            elif line[0] == "go" and len(line) in (3, 4):
                at = yield (float(line[1]), float(line[2]), float(line[3]) if len(line) == 4 else at[2])
            else:
                print("?")
        except ValueError:
            print("numbers, please")


# ---- the commands ---------------------------------------------------------------------------------------

def cmd_where(args) -> int:
    path, spec = spec_of(args.module)
    base = base_of(args.module, spec)
    print(f"{args.module} ({path.name}): base X {base['x']:.1f}  Y {base['y']:.1f}  yaw {base['yaw']:.1f} on the table")
    for name, point in spec.points.items():
        x, y = to_table(base, (point.location.x, point.location.y))
        print(f"  {name}: X {point.location.x:.1f}  Y {point.location.y:.1f}  Z {point.location.z:.1f} in the module"
              f"  ->  X {x:.1f}  Y {y:.1f} on the table (the shuttle's place)")
    return 0


def cmd_shuttle(args) -> int:
    import asyncio
    if args.to:
        def once(at):
            yield (args.to[0], args.to[1], args.rz if args.rz is not None else at[2])
            yield None
        moves = once
    elif args.jog:
        moves = jog_steps
    else:
        x, y, rz = shuttle_pose(args.planar, args.xbot)
        print(f"shuttle {args.xbot} at X {x:.2f}  Y {y:.2f}  Rz {rz:.1f}")
        return 0
    x, y, rz = asyncio.run(_shuttle(args.planar, args.xbot, moves))
    print(f"shuttle {args.xbot} at X {x:.2f}  Y {y:.2f}  Rz {rz:.1f}")
    return 0


def cmd_point(args) -> int:
    path, spec = spec_of(args.module)
    base = base_of(args.module, spec)
    x, y, rz = (args.at[0], args.at[1], 0.0) if args.at else shuttle_pose(args.planar, args.xbot)
    px, py = to_base(base, (x, y))
    name = args.name or (next(iter(spec.points)) if spec.points else "Point")
    row = {"module": args.module, "point": name, "shuttle_x": round(x, 2), "shuttle_y": round(y, 2), "z": args.z,
           "axis_mm": args.axis, "base_x": base["x"], "base_y": base["y"], "base_yaw": base["yaw"],
           "x": round(px, 1), "y": round(py, 1), "note": args.note}
    where = record(args.out, "points", row)
    old = spec.points.get(name)
    print(f"{args.module} {name} in the module's frame: X {px:.1f}  Y {py:.1f}  Z {args.z:.1f}"
          + (f"   (the spec has X {old.location.x:.1f}  Y {old.location.y:.1f}  Z {old.location.z:.1f})" if old else ""))
    print(f"  spec ({path.name}):  {name}: {{..., location: {{x: {px:.1f}, y: {py:.1f}, z: {args.z:.1f}}}}}")
    print(f"  recorded in {where}")
    return 0


def c3(robot: str):
    from modpy.c3bridge import C3Bridge
    host, port = ROBOTS[robot]
    bridge = C3Bridge(host, port, timeout=3.0)
    bridge.connect()
    return bridge


def cmd_robot(args) -> int:
    if args.robot not in ROBOTS:
        raise SystemExit(f"robot: one of {', '.join(ROBOTS)}")
    if args.action == "read":
        bridge = c3(args.robot)
        try:
            for name in args.names or ["$POS_ACT", "$AXIS_ACT", "$TOOL", "$BASE", "$MODE_OP", "$OV_PRO"]:
                print(f"{name} = {bridge.read(name)}")
        finally:
            bridge.close()
        return 0
    if args.action == "touch":
        x, y, _ = (args.at[0], args.at[1], 0.0) if args.at else shuttle_pose(args.planar, args.xbot)
        bridge = c3(args.robot)
        try:
            tcp, frame = parse_pose(bridge.read("$POS_ACT")), parse_pose(bridge.read("$BASE"))
        finally:
            bridge.close()
        if any(abs(frame.get(k, 0.0)) > 1e-3 for k in "XYZABC"):
            print(f"warning: the robot's base is not the null frame ({frame}): select Base 0 on the smartPAD, "
                  "so the TCP is read in the robot's own base")
        row = {"robot": args.robot, "tcp_x": tcp["X"], "tcp_y": tcp["Y"], "tcp_z": tcp["Z"],
               "table_x": round(x, 2), "table_y": round(y, 2), "table_z": args.top, "note": args.note}
        where = record(args.out, "touches", row)
        print(f"{args.robot}: TCP X {tcp['X']:.2f}  Y {tcp['Y']:.2f}  Z {tcp['Z']:.2f}  =  table X {x:.2f}  Y {y:.2f}  Z {args.top:.2f}"
              f"   (recorded in {where})")
        return 0
    if args.action == "fit":
        path = args.out / "touches.csv"
        if not path.exists():
            raise SystemExit(f"no touches yet ({path})")
        with path.open(encoding="utf-8") as f:
            rows = [r for r in csv.DictReader(f) if r["robot"] == args.robot]
        pairs = [((float(r["tcp_x"]), float(r["tcp_y"]), float(r["tcp_z"])),
                  (float(r["table_x"]), float(r["table_y"]), float(r["table_z"]))) for r in rows]
        base = fit_base(pairs)
        print(f"{args.robot}'s base in the table's frame, from {len(pairs)} touches:")
        print(f"  X {base['x']:.1f}  Y {base['y']:.1f}  Z {base['z']:.1f}  yaw {base['yaw']:.2f}")
        print(f"  residuals (mm): {base['residuals']}  (more than 1 mm: touch again)")
        if (frame := in_module(args.robot, base)) is not None:
            print(f"  in its module's frame (RobotBase: aas-model's robots.py, the web UI's robots.ts inModule):"
                  f" X {frame['x']:.1f}  Y {frame['y']:.1f}  yaw {frame['yaw']:.2f}")
        print(f"  the table as a KUKA base, to enter on the smartPAD: {kuka_base_of_table(base)}")
        return 0
    raise SystemExit("robot: read, touch or fit")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--planar", default=os.environ.get("PLANAR_URL", "opc.tcp://localhost:4840/"),
                   help="the planar controller's OPC UA server")
    p.add_argument("--out", type=Path, default=Path("calibration"), help="where the CSV records go")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("where", help="a module's base and points on the table now")
    s.add_argument("module")
    s = sub.add_parser("shuttle", help="where a shuttle is; move or jog it")
    s.add_argument("xbot", type=int)
    s.add_argument("--to", nargs=2, type=float, metavar=("X", "Y"))
    s.add_argument("--rz", type=float)
    s.add_argument("--jog", action="store_true")
    s = sub.add_parser("point", help="a module's point from where the shuttle under its tool is")
    s.add_argument("module")
    s.add_argument("--xbot", type=int, default=1)
    s.add_argument("--at", nargs=2, type=float, metavar=("X", "Y"), help="the shuttle's X, Y if read elsewhere")
    s.add_argument("--z", type=float, required=True, help="the working point's height above TableBase, mm")
    s.add_argument("--axis", type=float, help="the axis position at the working height, mm (recorded)")
    s.add_argument("--name", help="the point's name (default: the spec's first)")
    s.add_argument("--note", default="")
    s = sub.add_parser("robot", help="read a robot's variables; record a touch; fit its base")
    s.add_argument("action", choices=("read", "touch", "fit"))
    s.add_argument("robot")
    s.add_argument("names", nargs="*", help="read: the variables (default: pose, axes, tool, base, mode)")
    s.add_argument("--xbot", type=int, default=1)
    s.add_argument("--at", nargs=2, type=float, metavar=("X", "Y"), help="touch: the mark's X, Y if not a shuttle's")
    s.add_argument("--top", type=float, default=0.0, help="touch: the mark's height above TableBase, mm")
    s.add_argument("--note", default="")
    args = p.parse_args(argv)
    return {"where": cmd_where, "shuttle": cmd_shuttle, "point": cmd_point, "robot": cmd_robot}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
