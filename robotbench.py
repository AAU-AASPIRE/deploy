"""Bench check of a robot module (Loading, Unloading, Scrapping: modpy on the research server, the robot over
the C3 Bridge), as bench.py is a linear axis module's. Only with someone at the robot, the smartPAD in T1 and
the enabling switch in hand: Reset and every job move the robot. The robot keeps its own safety; this tool
only asks the module, over its OPC UA server, as the agents do.

    python robotbench.py status Loading                 # no motion: the module, its skills, the robot's contract
    python robotbench.py reset Loading                  # Reset: AwaitJob, then Home (job 1): the robot goes home
    python robotbench.py skill Loading Home             # one skill, primitive or module level, until it ends
    python robotbench.py skill Loading PickFromTray     # an untaught job answers ErrorCode 90: the skill fails
    python robotbench.py clear Loading                  # after an abort: Clear, then Reset

Ctrl-C while a skill runs stops the module (Stop): the robot finishes the job it runs (AwaitJob), as a
module stopped during a job does. The robot's own stop (the smartPAD) is for emergencies.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "aseptic-line" / "cell" / "sim"))
from modgen import SPECS, load                        # noqa: E402
from modgen.library import SKILL_STATES, STATES      # noqa: E402

SESSION = "robotbench"
NAMES = {v: k for k, v in STATES.items()}
SKILL_NAMES = {v: k for k, v in SKILL_STATES.items()}
CONTRACT = ("Ready", "Busy", "Done", "JobDone", "Error", "ErrorCode")


def spec_of(module: str):
    for path in sorted((SPECS / "python").glob("*.yaml")):
        spec = load(path)
        if spec.module == module:
            return spec
    sys.exit(f"no robot module {module} in {SPECS / 'python'}")


class RobotBench:
    def __init__(self, module: str, host: str | None, port: int):
        from module_ua import ModuleUa
        self.spec = spec_of(module)
        self.module = module
        self.ua = ModuleUa(port, module, host=host or self.spec.targets["lab"].host)

    def state(self) -> str:
        return NAMES.get(self.ua.value("Module/State"), "?")

    def contract(self) -> str:
        return "  ".join(f"{name}={self.ua.value(f'Equipment/Robot/{name}')!s}" for name in CONTRACT)

    def show(self):
        print(f"{self.module}: {self.state()}, occupied={self.ua.value('Occupation/Occupied')}")
        print(f"  robot: {self.contract()}")
        skills = [*self.spec.skills, *self.spec.composites]
        print("  skills: " + ", ".join(f"{s}={SKILL_NAMES.get(self.ua.value(f'Skills/{s}/State'), '?')}" for s in skills))

    def wait_state(self, wanted: set[str], limit: float) -> str:
        t0 = time.monotonic()
        while time.monotonic() - t0 < limit:
            state = self.state()
            print(f"  {time.monotonic() - t0:5.1f} s  {state:10} {self.contract()}", flush=True)
            if state in wanted:
                return state
            time.sleep(0.25)
        return self.state()

    def call(self, path: str, *args):
        answer = self.ua.call(path, SESSION, *args)
        print(f"{path} -> {answer}", flush=True)
        return answer


def status(bench, args):
    bench.show()


def reset(bench, args):
    if bench.state() not in ("Stopped", "Idle"):
        sys.exit(f"Reset only from Stopped (it is {bench.state()}): clear an aborted module first")
    if bench.call("Module/Reset")[0]:
        try:
            state = bench.wait_state({"Idle", "Aborted", "Stopped"}, args.limit)
        except KeyboardInterrupt:
            print("\nCtrl-C: Stop (the robot finishes its job)")
            bench.call("Module/Stop")
            raise
        print("OK: Idle, the robot home" if state == "Idle" else f"not Idle: {state}")


def clear(bench, args):
    if bench.state() != "Aborted":
        sys.exit(f"Clear only from Aborted (it is {bench.state()})")
    if bench.call("Module/Clear")[0]:
        bench.wait_state({"Stopped"}, 30)
        reset(bench, args)


def skill(bench, args):
    name = args.skill
    params = []
    if name in bench.spec.composites:
        params = [p.default for p in bench.spec.composites[name].parameters.values()]
    elif name not in bench.spec.skills:
        sys.exit(f"{bench.module} has no skill {name}: {', '.join([*bench.spec.skills, *bench.spec.composites])}")
    if bench.state() == "Idle":
        bench.call("Module/Start")
        bench.wait_state({"Execute"}, 10)
    if bench.state() != "Execute":
        sys.exit(f"the module is {bench.state()}: reset it first (python robotbench.py reset {bench.module})")
    path = f"Skills/{name}"
    # Answered when it refuses or when its run has ended: watched meanwhile, so that the limit and Ctrl-C stop it.
    run = bench.ua.start(f"{path}/Start", SESSION, *params)
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < args.limit:
            answered = run.done()                       # before the state is read: an end read then is this run's
            if answered and not run.result()[0]:
                print(f"{path}/Start -> {run.result()}", flush=True)
                return
            state = SKILL_NAMES.get(bench.ua.value(f"{path}/State"), "?")
            print(f"  {time.monotonic() - t0:5.1f} s  {name}={state:10} {bench.contract()}", flush=True)
            if answered and state in ("Succeeded", "Failed", "Aborted"):
                error = bench.ua.value(f"{path}/ErrorID")
                print(f"{'OK' if state == 'Succeeded' else 'NOT OK'}: {name} {state} after {time.monotonic() - t0:.1f} s"
                      + (f", ErrorID {error}" if error else ""))
                return
            time.sleep(0.25)
        print(f"{name} not done within {args.limit:.0f} s: Stop")
        bench.call("Module/Stop")
    except KeyboardInterrupt:
        print("\nCtrl-C: Stop (the robot finishes its job)")
        bench.call("Module/Stop")


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("stage", choices=["status", "reset", "skill", "clear"])
    p.add_argument("module", help="Loading, Unloading or Scrapping")
    p.add_argument("skill", nargs="?", help="skill: its name (Home, PickFromTray, Loading, ...)")
    p.add_argument("--host", help="default: the spec's lab target (the research server)")
    p.add_argument("--port", type=int, default=4840)
    p.add_argument("--limit", type=float, default=90.0, help="seconds to wait for a reset or a skill")
    args = p.parse_args()
    if args.stage == "skill" and not args.skill:
        p.error("skill: name the skill")
    bench = RobotBench(args.module, args.host, args.port)
    occupy = args.stage != "status"
    try:
        if occupy:
            print("Occupy ->", bench.ua.call("Occupation/Occupy", SESSION))
        {"status": status, "reset": reset, "skill": skill, "clear": clear}[args.stage](bench, args)
    finally:
        if occupy:
            try:
                print("Release ->", bench.ua.call("Occupation/Release", SESSION))
            except Exception as e:  # noqa: BLE001
                print("Release failed:", e)
        bench.ua.close()


if __name__ == "__main__":
    main()
