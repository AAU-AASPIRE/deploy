"""Bench check of a module's linear axis on its Raspberry Pi: the home switch, homing and moves, every
motion under a watchdog. Only with someone at the bench: Reset and Home drive the axis to its switch.

    python bench.py status                     # no motion: the module, the axis and the PWM channels
    python bench.py switch                     # no motion: the home switch while you press it by hand
    python bench.py home                       # Reset, which homes the axis; stopped if not home in time
    python bench.py move --to 10               # MoveAxis 10 mm away from the switch, then Home
    python bench.py move --to 40 --stay        # ... and stay there, e.g. to measure a position
    python bench.py run --skill Capping --spec ../aseptic-line/cell/modules/capping.yaml   # a module level skill
    python bench.py home --spec ../aseptic-line/cell/modules/stoppering.yaml --limit 12

The module, its Pi, its axis (the equipment with a position), the axis's home switch and its speed
come from the module spec (default cell/modules/filling.yaml, target pi). A motion's watchdog is a
timer started before the motion is called: past its limit, or when an OPC UA call or read fails, it
turns every PWM channel off on the Pi over SSH (no OPC UA needed, so it works while the server
stalls) and then aborts the module. The motor then gets no step pulses until FORTE starts again
(cd ~/forte && docker compose restart), which enables its channels itself.
"""
from __future__ import annotations

import argparse
from concurrent.futures import Future
from pathlib import Path
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]                # AAU-AASPIRE: the repositories side by side
sys.path.insert(0, str(ROOT / "aseptic-line" / "cell" / "sim"))
from modgen import SPECS, load                        # noqa: E402
from modgen.library import SKILL_STATES, STATES      # noqa: E402

SESSION = "bench"
PORT = 4840
# Every exported channel to duty 0 and disabled, as the container's entrypoint does when FORTE ends
# (forte-runtime's pi/compose.yaml); through the running container, else through a new one.
OFF = ('for c in /hostsys/class/pwm/pwmchip*/pwm[0-9]*; do [ -d "$c" ] && '
       '{ echo 0 > "$c/duty_cycle"; echo 0 > "$c/enable"; }; done 2>/dev/null')
PWM_OFF = (f"docker exec forte sh -c '{OFF}' || docker run --rm -v /sys/class/pwm:/hostsys/class/pwm "
           f"-v /sys/devices/platform:/hostsys/devices/platform busybox:1.36 sh -c '{OFF}'")
PWM_STATE = ('for c in /sys/class/pwm/pwmchip*/pwm[0-9]*; do [ -d "$c" ] && '
             'echo "$c enable=$(cat $c/enable) duty_cycle=$(cat $c/duty_cycle) period=$(cat $c/period)"; done; true')


class Axis:
    """The module's linear axis as its spec describes it."""

    def __init__(self, spec):
        found = [(name, item.position) for name, item in spec.equipment.items() if getattr(item, "position", None)]
        if len(found) != 1:
            sys.exit(f"{spec.module} has {len(found)} axes with a position; this check takes one")
        self.name, position = found[0]
        self.home, self.speed, self.maximum = position.home, position.speed, position.maximum

    def seconds(self, distance: float) -> float:
        """How long a move over ``distance`` mm may take: at the axis's speed, plus 1.5 s."""
        return abs(distance) / self.speed + 1.5


class Bench:
    def __init__(self, args):
        from module_ua import ModuleUa
        self.spec = load(args.spec)
        target = self.spec.targets[args.target]
        self.host, self.user = args.host or target.host, args.user or target.user or "admin"
        self.axis = Axis(self.spec)
        self.port = getattr(args, "port", None) or PORT
        self.ua = ModuleUa(self.port, self.spec.module, host=self.host)

    def value(self, item: str):
        return self.ua.value(f"Equipment/{self.axis.name}/{item}")

    def referenced(self):
        """Refuse a move when the axis was moved without the program: it counts its position by time (no
        encoder), so a carriage moved by hand off the switch still reads 0 mm, and a move to 40 mm would
        start from wherever it is. At 0 mm the switch must be pressed."""
        if not self.value("Homed"):
            sys.exit("Not referenced: home it first (python bench.py home)")
        if abs(self.value("ActualPosition")) < 0.5 and not self.value(self.axis.home):
            sys.exit(f"The axis reads 0 mm but {self.axis.home} is free: it was moved by hand. Home it first "
                     "(python bench.py home)")

    def show(self) -> str:
        home, homed, position = (self.value(i) for i in (self.axis.home, "Homed", "ActualPosition"))
        return f"{self.axis.home}={home!s:5} Homed={homed!s:5} Position={position:.1f} mm"

    def ssh(self, command: str) -> subprocess.CompletedProcess:
        return subprocess.run(["ssh", "-o", "BatchMode=yes", f"{self.user}@{self.host}", command],
                              capture_output=True, text=True, timeout=30)

    def pwm_off(self, why: str):
        print(f"\n!!! {why}: every PWM channel off over SSH", flush=True)
        try:
            done = self.ssh(PWM_OFF)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"    PWM NOT off ({e!r}): USE THE EMERGENCY STOP", flush=True)
            return
        print(f"    PWM off (exit {done.returncode}) {done.stderr.strip()}"
              + ("" if done.returncode == 0 else "\n    It may still run: USE THE EMERGENCY STOP"), flush=True)
        print("    No step pulses until FORTE starts again: cd ~/forte && docker compose restart", flush=True)

    def abort(self) -> bool:
        try:
            answer = self.ua.call("Module/Abort", SESSION)
        except Exception as e:
            print("    Abort failed:", e, flush=True)
            return False
        print("    Abort ->", answer, flush=True)
        return not (answer and answer[0] is False)

    def skill_start(self, skill: str, *args) -> Future:
        """A skill's Start, its answer to come: when it refuses, or when its run has ended."""
        return self.ua.start(f"Skills/{skill}/Start", SESSION, *args)

    def guarded(self, limit: float, start, done, what: str, verbose: bool = True, skill: str = "") -> bool:
        """``start`` a motion under a timer started first; True once ``done()``. Past ``limit`` s, or
        when a call or a read fails, the PWM goes off over SSH and the module is aborted; Ctrl-C aborts
        the module (everything off), and turns the PWM off when the abort fails. ``skill``: the skill
        started, given up once it has run and is Failed or Aborted; ``start`` then gives a future (``skill_start``),
        since a skill's Start is answered when its run has ended: the motion is watched meanwhile, and ``done()`` asked
        only once this run is seen, not the last one's end. ``verbose``: print the axis every 0.1 s."""
        fired = threading.Event()
        timer = threading.Timer(limit, lambda: (fired.set(), self.pwm_off(f"{what} not done in {limit:.1f} s")))
        timer.start()
        t0, ran = time.monotonic(), False
        try:
            answer = start()
            run = answer if isinstance(answer, Future) else None
            if run is None:
                print(f"{what} ->", answer, flush=True)
                if answer and answer[0] is False:       # refused: nothing moves
                    timer.cancel()
                    return False
            while not fired.is_set():
                if run is not None and run.done():
                    answer, run = run.result(), None
                    print(f"{what} ->", answer, flush=True)
                    if answer[0] is False:              # refused: nothing moves
                        timer.cancel()
                        return False
                    if answer[1]:                       # its run has ended, badly
                        timer.cancel()
                        print(f"NOT OK: {what}: the skill ended with ErrorID {answer[1]}"
                              f" after {time.monotonic() - t0:.1f} s | {self.show()}", flush=True)
                        return False
                if verbose:
                    print(f"  {time.monotonic() - t0:4.1f} s  {self.show()}", flush=True)
                if (run is None or ran) and done():
                    timer.cancel()
                    print(f"OK: {what} after {time.monotonic() - t0:.1f} s | {self.show()}", flush=True)
                    return True
                if skill:                               # its last run's Failed is not this one's: seen running first
                    state = self.ua.value(f"Skills/{skill}/State")
                    if ran and state in (SKILL_STATES["Failed"], SKILL_STATES["Aborted"]):
                        timer.cancel()
                        print(f"NOT OK: {what}: the skill ended {'Failed' if state == SKILL_STATES['Failed'] else 'Aborted'}"
                              f" after {time.monotonic() - t0:.1f} s | {self.show()}", flush=True)
                        return False
                    ran = ran or state == SKILL_STATES["Running"]
                time.sleep(0.1)
        except KeyboardInterrupt:
            timer.cancel()
            print(f"\nCtrl-C during {what}", flush=True)
            if not self.abort():
                self.pwm_off("The abort failed")
            raise
        except Exception as e:
            timer.cancel()
            if not fired.is_set():
                self.pwm_off(f"OPC UA failed during {what} ({e!r})")
            self.abort()                                # as past the limit: not left in Execute
            return False
        timer.join()
        self.abort()
        return False


def status(bench, args):
    print(f"{bench.spec.module} on {bench.host}: state {bench.ua.value('Module/State')} | {bench.show()}")
    print(bench.ssh(PWM_STATE).stdout.strip() or "no PWM channel exported")


def switch(bench, args):
    """No motion: print the home switch at every change, for up to 10 presses or 300 s."""
    print(f"No motion. Press and release {bench.axis.home} up to 10 times (300 s): free FALSE, pressed TRUE.",
          flush=True)
    last, presses, t0 = None, 0, time.monotonic()
    while time.monotonic() - t0 < 300 and presses < 10:
        try:
            now = bench.value(bench.axis.home)
        except Exception as e:                      # e.g. the OPC UA server stalled: connect again
            print(f"  {time.monotonic() - t0:5.1f} s  connection lost ({type(e).__name__}), connecting again",
                  flush=True)
            from module_ua import ModuleUa
            bench.ua = ModuleUa(bench.port, bench.spec.module, host=bench.host)
            continue
        if now != last:
            presses += last is True and now is False
            print(f"  {time.monotonic() - t0:5.1f} s  {bench.axis.home} = {now}"
                  + (f"   (press {presses})" if now is False and presses else ""), flush=True)
            last = now
        time.sleep(0.02)
    print(f"{presses} presses and releases seen")


def home(bench, args):
    """Home the axis: by the Home skill in Execute, else by Reset (its Resetting procedure homes it)."""
    if bench.value(bench.axis.home):
        sys.exit(f"{bench.axis.home} is TRUE already: move the carriage off the switch first (or a wire is open)")
    limit = args.limit or bench.axis.seconds(bench.axis.maximum) + 1
    running = bench.ua.value("Module/State") == STATES["Execute"]
    what = "Home" if running else "Reset"
    start = (lambda: bench.skill_start("Home")) if running else (lambda: bench.ua.call("Module/Reset", SESSION))
    if not bench.guarded(limit, start, lambda: bench.value(bench.axis.home),
                         f"{what} (the switch reached within {limit:.1f} s)", skill="Home" if running else ""):
        print(f"    Farther than {bench.axis.speed * (limit - 2.5):.0f} mm from the switch? "
              "Run again with a longer --limit.")
        return
    if not running:
        bench.ua.expect("Module/State", STATES["Idle"], timeout=15)
        print("Module Idle |", bench.show())


def move(bench, args):
    """MoveAxis to ``--to`` mm from the switch, then Home unless ``--stay``."""
    bench.referenced()
    if bench.ua.value("Module/State") != STATES["Execute"]:
        print("Start ->", bench.ua.call("Module/Start", SESSION))
        bench.ua.expect("Module/State", STATES["Execute"], timeout=10)
    there = lambda: (abs(bench.value("ActualPosition") - args.to) < 0.5                  # noqa: E731
                     and bench.ua.value("Skills/MoveAxis/State") == SKILL_STATES["Succeeded"])
    limit = bench.axis.seconds(args.to - bench.value("ActualPosition"))
    if not bench.guarded(limit, lambda: bench.skill_start("MoveAxis", args.to), there,
                         f"MoveAxis {args.to} mm", skill="MoveAxis"):
        return
    if args.stay:
        print(f"Staying at {args.to} mm. Home it afterwards: python bench.py home")
        return
    bench.guarded(bench.axis.seconds(args.to), lambda: bench.skill_start("Home"),
                  lambda: bench.value(bench.axis.home), "Home (the switch reached)", skill="Home")


def run(bench, args):
    """A module level skill (``--skill``) once, with its parameters' defaults, until it succeeds."""
    if args.skill not in bench.spec.composites:
        sys.exit(f"{bench.spec.module} has no module level skill {args.skill}: {', '.join(bench.spec.composites)}")
    bench.referenced()
    if bench.ua.value("Module/State") != STATES["Execute"]:
        print("Start ->", bench.ua.call("Module/Start", SESSION))
        bench.ua.expect("Module/State", STATES["Execute"], timeout=10)
    params = [p.default for p in bench.spec.composites[args.skill].parameters.values()]
    state = f"Skills/{args.skill}/State"
    succeeded = lambda: bench.ua.value(state) == SKILL_STATES["Succeeded"]      # noqa: E731
    # Down the whole travel and back, plus what the skill waits for (a crimp, a dose).
    limit = args.limit or 2 * bench.axis.seconds(bench.axis.maximum) + 10
    bench.guarded(limit, lambda: bench.skill_start(args.skill, *params), succeeded,
                  f"{args.skill} (done within {limit:.1f} s)", skill=args.skill)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("stage", choices=["status", "switch", "home", "move", "run"])
    parser.add_argument("--spec", default=str(SPECS / "filling.yaml"), help="module spec (its target names the Pi)")
    parser.add_argument("--target", default="pi")
    parser.add_argument("--host", help="default: the target's host in the spec")
    parser.add_argument("--user", help="SSH login; default: the target's user in the spec")
    parser.add_argument("--port", type=int, default=PORT, help="the module's OPC UA port")
    parser.add_argument("--limit", type=float, help="home: seconds before the watchdog stops the axis "
                                                    "(default: the axis's whole travel at its speed, plus 2.5 s)")
    parser.add_argument("--to", type=float, default=10.0, help="move: the position in mm from the switch")
    parser.add_argument("--stay", action="store_true", help="move: do not home afterwards")
    parser.add_argument("--skill", help="run: the module level skill to run (its parameters at their defaults)")
    args = parser.parse_args()
    bench = Bench(args)
    stage = {"status": status, "switch": switch, "home": home, "move": move, "run": run}[args.stage]
    occupy = args.stage in ("home", "move", "run")
    try:
        if occupy:
            print("Occupy ->", bench.ua.call("Occupation/Occupy", SESSION))
        stage(bench, args)
    finally:
        if occupy:
            try:
                print("Release ->", bench.ua.call("Occupation/Release", SESSION))
            except Exception as e:
                print("Release failed:", e)
        bench.ua.close()


if __name__ == "__main__":
    main()
