"""One job of a robot's own program at a time, straight over its C3 Bridge, with its gripper: to see on the real robot whether its
points are right, before its module runs it. The robot module (robotbench.py) is not needed for it and must not run a skill meanwhile.

    python robotrun.py KUKA4 set --from ../aaspire-internal/cad/cell/robots/KUKA4     # its tools, bases and points, from AaspireSet.src and AaspireVars.dat; no motion
    python robotrun.py KUKA1 nests                       # which nest stands in each holder; to change it: nests S1=1 W1=3 (big vials at S1, syringes at W1), W1=0 (none)
    python robotrun.py KUKA4 home
    python robotrun.py KUKA4 pick --over 50              # over the shuttle's place, 50 mm higher than for a pick
    python robotrun.py KUKA4 place 113 --over 50         # over nest 1, slot 13
    python robotrun.py KUKA4 place 113 --x 1.5 --y -0.5  # shifted, in the nest's base
    python robotrun.py KUKA4 place 101 --tip 10          # the pointer in the gripper: its end 10 mm over the point of the plug in slot 1
    python robotrun.py KUKA4 pick --tip 10               # and 10 mm over the rim of the shuttle's holder
    python robotrun.py KUKA1 pick 301 --tip 10           # KUKA1 has its nest at pick
    python robotrun.py KUKA4 open                        # its gripper: open, close
    python robotrun.py KUKA1 place --product 3 --over 15 # KUKA1 has its nest at pick and the shuttle at place: 15 mm over a syringe on the shuttle
    python robotrun.py KUKA4 cycle 113 --over 50         # open, pick, close, place, open, home (KUKA1: from the nest to the shuttle)
    python robotrun.py KUKA5 cycle --product 3           # KUKA5 has no nest and no slots: from the shuttle into the box for rejects (its place)

At the robot, before: T1, the program selected (AaspireOutfeed; KUKA1: AaspireInfeed, KUKA5: AaspireReject), the enabling switch and Start held until it waits
for a job. In T1 it moves only while a person holds both; let go and it stops. In AUT this program refuses, unless ``--aut``.

The override is set to 100 % (``--override``): the program has its own speeds (AAS_FAST, AAS_SLOW, AAS_SWING in its AaspireVars). What is asked is said first, and where the tool point ended is read back. ``pick`` and
``place`` are the robot's jobs 2 and 3, which go down with the gripper as it is: ``open`` it first.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys
import time

import krl
from gripper import HOST as ESP, PORT as ESP_PORT, message, send
from modpy.c3bridge import C3Bridge, C3Error
from modpy.c3bridge import krl as as_krl
from modpy.devices import TcpLink

PROGRAM = {"KUKA1": "AaspireInfeed", "KUKA4": "AaspireOutfeed", "KUKA5": "AaspireReject"}
GRIPPER = {"KUKA1": 2, "KUKA4": 3, "KUKA5": 1}          # seen in the lab, 16 Dec 2026
JOBS = {"home": 1, "pick": 2, "place": 3}
ERRORS = {1: "no such job", 90: "a tool, a base, the home or a point is not filled in", 91: "no such nest or slot", 92: "the arm cannot reach it, or the air over it", 93: "it ended more than 5 mm beside a place it went to joint by joint",
          94: "that nest stands in neither holder (nests)"}
POINTER, RING = 50.0, 25.0                               # the pointer's end under the tool point; AAS_P_SHUTTLE over the holder's rim (aaspire-internal cad/teaching, cad/cell)
PLUG = {1: 0.0, 2: -10.0, 3: 22.0, 4: 4.0}                # each nest's own plugs: their points over those of the big vial's nest, where base 6 is
HOLDERS = {"KUKA1": ("S1", "W1"), "KUKA4": ("S3", "E1")}           # a robot's two nest holders, bases 6 and 7, as AAS_HOLDS has them
SLOT_JOB = {"KUKA1": "pick", "KUKA4": "place"}           # which of the two is at the nest
NESTS = ("none", "big vials", "small vials", "syringes", "cartridges")


class NotReady(Exception):
    """Something at the robot is not as a job needs it; nothing was sent."""


def numbers(text: str) -> dict[str, float]:
    return {k: float(v) for k, v in re.findall(r"\b([XYZABCM]|A[1-6])\s+(-?[\d.]+(?:E[-+]?\d+)?)", text)}


def settings(text: str) -> dict[str, str]:
    """The tools and bases AaspireSet.src enters: ours only (5 to 9)."""
    found = dict(re.findall(r"^((?:TOOL|BASE|LOAD)_DATA\[\d+\])=(\{.*\})", text, re.M))
    if not found or any(int(re.search(r"\d+", k)[0]) not in (5, 6, 7, 8, 9) for k in found):
        raise ValueError("not an AaspireSet.src with tools and bases 5 to 9 only")
    return found


def points(text: str) -> dict[str, str]:
    """The home, the points, axis 4's correction, the nest's turn and its places' distances, as this robot's AaspireVars.dat has them."""
    return dict(re.findall(r"^DECL GLOBAL \w+ (AAS_(?:HOME|NEST_A7?|TRIM4|P_SHUTTLE|P_BIN))=(\{.*?\}|-?[\d.]+)", text, re.M)
                + re.findall(r"^(AAS_NEST_PITCH_[XY]\[\d\])=(-?[\d.]+)", text, re.M))


def over(bridge, robot: str, what: str, product: int, tip: float) -> float:
    """AAS_OFFSET_Z for the pointer's end ``tip`` mm over a plug's point (at the nest) or the rim of the holder (at the shuttle)."""
    at_nest = what == SLOT_JOB.get(robot)
    z = float(bridge.read(f"AAS_{'NEST' if at_nest else 'SHUTTLE'}_Z[{product}]"))
    drop = float(read(bridge, f"AAS_DROP[{product}]") or 1.0) if at_nest and what == "place" else 0.0      # the program lets go that far over the place
    return round(tip + (PLUG[product] + POINTER - drop - z if at_nest else POINTER - RING - z), 3)


def alike(a: str, b: str) -> bool:
    if "{" not in a + b:
        return abs(float(a) - float(b)) < 0.001
    a, b = numbers(a), numbers(b)
    return all(abs(a.get(k, 0.0) - b.get(k, 0.0)) < 0.001 or abs(abs(a.get(k, 0.0) - b.get(k, 0.0)) - 360) < 0.001 for k in a.keys() | b.keys())


def empty(value: str) -> bool:
    """Nothing entered yet: all zero, or a load of -1 kg."""
    if "{" not in value:
        return float(value) == 0
    n = numbers(value)
    return not any(n.values()) or n.get("M", 0.0) < 0


def enter(bridge, text: str, replace: bool = False, dat: str = "") -> list[str]:
    """The tools, the bases and the points of ``dat`` written and read back; nothing is, if one holds something else, unless ``replace``."""
    wanted = {**settings(text), **points(dat)}
    if float(wanted.get("AAS_TRIM4", 0)) == 0 and not read(bridge, "AAS_TRIM4"):
        wanted.pop("AAS_TRIM4", None)                                             # a robot with the program from before it, and nothing to correct
    if not read(bridge, "AAS_NEST_A7"):
        wanted.pop("AAS_NEST_A7", None)                                           # one that knows only its first holder
    if dat and (read(bridge, "AAS_BUSY") == "TRUE" or read(bridge, "AAS_START") == "TRUE"):
        raise NotReady("it is at a job: wait for it to end")
    has = {k: bridge.read(k) for k in wanted}
    if (other := [k for k, v in has.items() if not empty(v) and not alike(v, wanted[k])]) and not replace:
        raise NotReady("already filled in with something else: " + ", ".join(f"{k} {has[k]}" for k in other) + " (--replace)")
    for k, v in wanted.items():
        bridge.write(k, v)
        if not alike(bridge.read(k), v):
            raise NotReady(f"{k} was not taken: it reads {bridge.read(k)}")
    return [f"{k} = {v}" for k, v in wanted.items()]


def nests(bridge, robot: str, wanted: dict[str, int]) -> list[str]:
    """Which nest stands in each holder, after ``wanted`` (holder: nest, 0 none) is entered. As the robot's job 4, but without its program running."""
    holders = HOLDERS[robot]
    if wanted and (read(bridge, "AAS_BUSY") == "TRUE" or read(bridge, "AAS_START") == "TRUE"):
        raise NotReady("it is at a job: wait for it to end")
    if not read(bridge, "AAS_HOLDS[1]"):
        raise NotReady("its program does not know what its holders contain: it needs the files of 29 Dec 2026 or later")
    for holder, nest in wanted.items():
        bridge.write(f"AAS_HOLDS[{holders.index(holder) + 1}]", str(nest))
    found = [int(float(read(bridge, f"AAS_HOLDS[{i}]"))) for i in (1, 2)]
    return [f"{holder}: {nest} ({NESTS[nest]})" for holder, nest in zip(holders, found)]


def check(bridge, robot: str, aut: bool = False) -> None:
    """The program selected, in T1, waiting for a job; else what to do at the robot."""
    values = {name: read(bridge, name) for name in ("$MODE_OP", "$PRO_NAME1[]", "$PRO_STATE1", "AAS_READY", "AAS_START")}
    if values["$MODE_OP"] != "#T1" and not (aut and values["$MODE_OP"] == "#AUT"):
        raise NotReady(f"it is in {values['$MODE_OP'].lstrip('#')}, not in T1")
    if values["$PRO_NAME1[]"].strip('"').upper() != PROGRAM[robot].upper():
        raise NotReady(f"select {PROGRAM[robot]} on the smartPAD (selected: {values['$PRO_NAME1[]'] or 'nothing'})")
    if values["AAS_START"] == "TRUE":
        raise NotReady("a job is already asked for (AAS_START): wait for it to end")
    if values["AAS_READY"] != "TRUE":
        raise NotReady("the program does not wait for a job: hold the enabling switch and Start until the robot is home and stands")


def read(bridge, name: str) -> str:
    try:
        return bridge.read(name)
    except C3Error:
        return ""


def job(bridge, number: int, writes: dict, seconds: float, say=print, sleep=time.sleep, clock=time.monotonic) -> int:
    """The contract of AaspireVars: the job and what it needs, Start, the answer, Start off. The error code, 0 if none."""
    for name, value in {"AAS_START": False, **writes, "AAS_JOB": number}.items():
        bridge.write(name, as_krl(value))
    sleep(0.2)
    bridge.write("AAS_START", "TRUE")
    end, told, idle = clock() + seconds, False, 0
    try:
        while True:
            if read(bridge, "AAS_ERROR") == "TRUE":
                return int(float(read(bridge, "AAS_ERROR_CODE") or 0)) or -1
            if read(bridge, "AAS_DONE") == "TRUE":
                return 0
            # neither waiting nor at it: the program was started again from its top, where it wants to see Start off first
            idle = idle + 1 if "TRUE" not in (read(bridge, "AAS_READY"), read(bridge, "AAS_BUSY")) else 0
            if idle >= 10:
                bridge.write("AAS_START", "FALSE")
                say("  the program was started again: hold Start, it goes home and then on with the job")
                while clock() < end and "TRUE" not in (read(bridge, "AAS_READY"), read(bridge, "AAS_BUSY"), read(bridge, "AAS_DONE")):
                    sleep(0.1)
                if read(bridge, "AAS_READY") == "TRUE":
                    bridge.write("AAS_START", "TRUE")
                idle, told = 0, True
            if clock() > end:
                raise TimeoutError(f"no answer after {seconds:.0f} s; the job is still the robot's: it goes on when Start is held")
            if not told and read(bridge, "$PRO_STATE1") == "#P_STOP":
                say("  it stands: hold the enabling switch and Start")
                told = True
            sleep(0.1)
    finally:
        bridge.write("AAS_START", "FALSE")


def steps(robot: str, what: str) -> list[str]:
    return ["open", "pick", "close", "place", "open", "home"] if what == "cycle" else [what]


def where(bridge) -> str:
    at, axes = numbers(read(bridge, "$POS_ACT")), numbers(read(bridge, "$AXIS_ACT"))
    place = " ".join(f"{k} {at[k]:.2f}" for k in "XYZABC" if k in at) or "(no position)"
    return f"at {place}   axes " + " ".join(f"{axes.get(f'A{i}', 0):.1f}" for i in range(1, 7))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("robot", choices=PROGRAM)
    p.add_argument("what", choices=["set", "nests", "home", "pick", "place", "open", "close", "cycle"])
    p.add_argument("slot", nargs="*", help="the nest times 100 plus the slot: 113 is nest 1 (big vials), slot 13; for nests: W1=3, syringes at W1")
    p.add_argument("--over", type=float, default=0.0, metavar="MM", help="stay this far over the point")
    p.add_argument("--tip", type=float, metavar="MM", help="instead of --over, with the pointer in the gripper: its end this far over the plug's point or the holder's rim")
    p.add_argument("--x", type=float, default=0.0, metavar="MM")
    p.add_argument("--y", type=float, default=0.0, metavar="MM", help="shift the point, in the base it is given in")
    p.add_argument("--product", type=int, choices=(1, 2, 3, 4), help="1 big vial, 2 small vial, 3 syringe, 4 cartridge (default: the slot's nest, or 1; KUKA1 place: that of the nest it picked from)")
    p.add_argument("--override", type=int, default=100, metavar="PERCENT")
    p.add_argument("--from", dest="folder", type=Path, help="set: the folder with the robot's AaspireSet.src and AaspireVars.dat")
    p.add_argument("--replace", action="store_true", help="set: over tools, bases and points that hold something else")
    p.add_argument("--wait", type=float, default=1.0, metavar="S", help="after the gripper opened or closed (default 1 s)")
    p.add_argument("--aut", action="store_true", help="also in AUT, where nobody holds the enabling switch")
    p.add_argument("--limit", type=float, default=180.0, help="seconds to wait for a job")
    args = p.parse_args(argv)
    given = {}
    try:
        if args.what == "nests":
            given = {h.upper(): int(n) for h, n in (s.split("=") for s in args.slot)}
        args.slot = int(args.slot[0]) if args.slot and args.what != "nests" else None
    except ValueError:
        p.error("a slot is a number, e.g. 113; a holder's nest is e.g. W1=3")
    if args.what == "nests" and (args.robot not in HOLDERS or any(n not in range(5) or h not in HOLDERS[args.robot] for h, n in given.items())):
        p.error("nests 1 to 4, 0 for none, at " + " or ".join(HOLDERS.get(args.robot, ["no holder: this robot has none"])))
    low = -60 if (args.robot, args.what) == ("KUKA1", "place") else 0           # its program lets go over the place there: less, to grip at the shuttle
    if not 1 <= args.override <= 100 or not low <= args.over <= 150 or max(abs(args.x), abs(args.y)) > 20:
        p.error("the override is 1 to 100, --over 0 to 150 mm (KUKA1 place: also under 0, as far as it lets go over the place), --x and --y at most 20 mm")
    if args.tip is not None and ((args.robot, args.what) not in (("KUKA4", "pick"), ("KUKA4", "place"), ("KUKA1", "pick"), ("KUKA5", "pick")) or args.over or not 0 <= args.tip <= 100):
        p.error("--tip is 0 to 100 mm, for pick and place of KUKA4 and pick of KUKA1 and KUKA5, without --over")
    if args.robot in SLOT_JOB and args.what in ("cycle", SLOT_JOB[args.robot]) and not args.slot:
        p.error("which slot, e.g. 113")
    if args.robot not in SLOT_JOB and args.slot:
        p.error(f"{args.robot} has no nest: no slot (say which --product)")

    bridge, link = C3Bridge(*krl.address(args.robot), timeout=5.0), None
    try:
        if args.what == "set":
            if args.folder is None:
                p.error("set: --from which folder")
            dat = args.folder / "AaspireVars.dat"
            print("\n".join(enter(bridge, (args.folder / "AaspireSet.src").read_text(encoding="ascii"), args.replace, dat.read_text(encoding="ascii") if dat.exists() else "")))
            return 0
        if args.what == "nests":
            print("\n".join(nests(bridge, args.robot, given)))
            return 0
        product = args.product or (args.slot // 100 if args.slot else 0 if (args.robot, args.what) == ("KUKA1", "place") else 1)      # 0: the program knows what it picked
        for what in steps(args.robot, args.what):
            if what in ("open", "close"):
                link = link or TcpLink(f"esp {ESP}", ESP, ESP_PORT, timeout=3.0, stale=3.0)
                took, answers = send(link, what, message(GRIPPER[args.robot], what), 4.0)
                print(f"gripper {GRIPPER[args.robot]} {what}: {answers} in {took * 1000:.0f} ms")
                time.sleep(max(args.wait, 0.0))
                continue
            check(bridge, args.robot, args.aut)
            if args.tip is not None:
                args.over = over(bridge, args.robot, what, product, args.tip)
            if args.over < 0:                                         # never under the place itself
                drop = float(read(bridge, f"AAS_DROP_SHUTTLE[{product}]") or 1.0) if product else 1.0
                if args.over < -drop:
                    raise NotReady(f"that is {-drop - args.over:g} mm under the place: it lets go {drop:g} mm over it" + ("" if product else " (say which --product)"))
            bridge.write("$OV_PRO", str(args.override))
            writes = {"AAS_PRODUCT": product, "AAS_SLOT": args.slot or 0, "AAS_OFFSET_X": args.x, "AAS_OFFSET_Y": args.y, "AAS_OFFSET_Z": args.over}
            print(f"{args.robot} {what} (job {JOBS[what]}), slot {args.slot or '-'}, {args.over:g} mm over the point, override {args.override} %", flush=True)
            code = job(bridge, JOBS[what], writes, args.limit)
            if code:
                print(f"  error {code}: {ERRORS.get(code, 'unknown')}; it did not go there")
                return 2
            print("  there, " + where(bridge), flush=True)
            for _ in range(50):                                      # ready again for the next
                if read(bridge, "AAS_READY") == "TRUE":
                    break
                time.sleep(0.1)
    except (NotReady, C3Error, OSError, TimeoutError, ValueError) as e:
        print(f"{args.robot}: {e}", file=sys.stderr)
        return 1
    finally:
        bridge.close()
        if link is not None:
            link.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
