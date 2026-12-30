"""Jog a module's linear axis by hand, note its points and calibrate its steps per mm: the module's own
MoveAxis over OPC UA, every move under bench.py's watchdog. Only with someone at the bench.

    python jog.py Filling                          # with the arrow keys; also Stoppering, Stoppering2, Capping
    python jog.py                                   # the filling module's axis, interactively
    python jog.py --spec ../aseptic-line/cell/modules/stoppering.yaml
    python jog.py --do "+20; mark FillPosition; -5; mark Rim"     # the commands given, then quit

The keys: arrow down and up move the head by one step, arrow right and left make the step bigger and smaller
(0.5, 1, 5, 10 mm), h homes it, m notes the position under a name, : takes one of the commands below, q ends.
One press is one step: what is pressed while the head moves is dropped. Ctrl-C while it moves aborts the module.

Commands (several on a line, separated by ;):

    +5  -2.5           jog by mm (+ away from the home switch, down the stroke)
    +800s  -160s       jog by steps (the step pulses the driver gets)
    to 40  to 6400s    go to a position, in mm or steps from the switch
    mark NAME [note]   record the position here as point NAME (calibration/axis-<Module>.csv)
    zero               start a measurement of steps per mm here (put the calliper on zero)
    measured 49.6      the distance the calliper shows since zero, in mm: the axis's real steps per mm
    home               the Home skill: up to the switch
    where  help  q

The axis has no encoder: its program counts its position by the time it steps, at the spec's speed
(``position.speed``, mm/s), with one step per PWM period (``Step``'s ``pwm.period_ns``). The steps
shown are that time times the step rate, the pulses the driver got. ``zero`` and ``measured`` turn the
pulses of a move and the distance measured into the real steps per mm and the speed the spec should
state for it; the measurement is recorded beside the points. Homing first is required (bench.py home).
"""
from __future__ import annotations

import argparse
import contextlib
import io
from pathlib import Path
import shlex
import sys
import time

from bench import PORT, SESSION, SKILL_STATES, SPECS, STATES, Bench, load
from calibrate import record

OUT = Path(__file__).resolve().parent / "calibration"
KEY_STEPS = (0.5, 1.0, 5.0, 10.0)          # mm a press; the program times its steps, so less than 0.5 mm is not sure


def step_rate(spec, axis: str) -> float:
    """Step pulses per second: the axis's PWM output's frequency."""
    pwms = [o.pwm for o in spec.equipment[axis].outputs.values() if getattr(o, "pwm", None)]
    if len(pwms) != 1:
        sys.exit(f"{axis} has {len(pwms)} PWM outputs; the jog takes one (its step output)")
    return 1e9 / pwms[0].period_ns


class Jog:
    def __init__(self, bench: Bench, out: Path = OUT, steps_per_mm: float | None = None):
        self.bench, self.out = bench, out
        position = bench.spec.equipment[bench.axis.name].position
        self.minimum, self.maximum, self.unit = position.minimum, position.maximum, position.unit
        self.rate = step_rate(bench.spec, bench.axis.name)
        self.steps_per_mm = steps_per_mm or self.rate / bench.axis.speed     # what the program assumes
        self.zero_at: float | None = None

    @property
    def name(self) -> str:
        return f"axis-{self.bench.spec.module}"

    def position(self) -> float:
        return self.bench.value("ActualPosition")

    def steps(self, mm: float) -> int:
        return round(mm * self.steps_per_mm)

    def where(self) -> str:
        mm = self.position()
        return f"{mm:7.2f} {self.unit} = {self.steps(mm):6d} steps  ({self.bench.axis.home}={self.bench.value(self.bench.axis.home)})"

    def ready(self):
        """Homed, referenced and in Execute (Start), as MoveAxis needs."""
        self.bench.referenced()
        if self.bench.ua.value("Module/State") != STATES["Execute"]:
            print("Start ->", self.bench.ua.call("Module/Start", SESSION))
            self.bench.ua.expect("Module/State", STATES["Execute"], timeout=10)

    def go(self, target: float) -> bool:
        """MoveAxis to ``target`` mm under the watchdog: done once Succeeded and the time the move needs
        has passed (a jog shorter than the last can end where the state still says Succeeded)."""
        if not self.minimum <= target <= self.maximum:
            print(f"refused: {target:.2f} {self.unit} is outside {self.minimum:g}..{self.maximum:g}")
            return False
        start = self.position()
        need = abs(target - start) / self.bench.axis.speed
        state = "Skills/MoveAxis/State"
        t0, failed = time.monotonic(), []

        def done():
            now = self.bench.ua.value(state)
            if now == SKILL_STATES["Failed"]:
                failed.append(self.bench.ua.value("Skills/MoveAxis/ErrorID"))
                return True
            return time.monotonic() - t0 >= need + 0.15 and now == SKILL_STATES["Succeeded"]
        ok = self.bench.guarded(self.bench.axis.seconds(target - start),
                                lambda: self.bench.skill_start("MoveAxis", target), done,
                                f"MoveAxis {target:.2f} {self.unit}", verbose=False, skill="MoveAxis")
        if failed:
            print(f"MoveAxis failed (ErrorID {failed[0]})")
        print(self.where())
        return ok and not failed

    def home(self) -> bool:
        if self.bench.ua.value("Module/State") != STATES["Execute"]:
            self.ready()
        return self.bench.guarded(self.bench.axis.seconds(self.position()),
                                  lambda: self.bench.skill_start("Home"),
                                  lambda: self.bench.value(self.bench.axis.home), "Home (the switch reached)",
                                  verbose=False, skill="Home")

    def mark(self, name: str, note: str = ""):
        mm = self.position()
        path = record(self.out, self.name, {"kind": "point", "name": name, "mm": f"{mm:.3f}",
                                            "steps": self.steps(mm), "steps_per_mm": f"{self.steps_per_mm:g}",
                                            "real_mm": "", "note": note})
        print(f"{name}: {mm:.2f} {self.unit} = {self.steps(mm)} steps -> {path}")

    def zero(self):
        self.zero_at = self.position()
        print(f"zero at {self.zero_at:.2f} {self.unit}: set the calliper (or gauge) to 0 here, move, then 'measured <mm>'")

    def measured(self, real: float, note: str = ""):
        """The distance measured since ``zero``: the real steps per mm and the speed the spec should
        state, from the pulses the program sent meanwhile."""
        if self.zero_at is None:
            print("no zero yet: 'zero' first")
            return
        if real == 0:
            print("a measured distance of 0 tells nothing")
            return
        commanded = self.position() - self.zero_at
        pulses = commanded * self.steps_per_mm
        real_spm = abs(pulses / real)
        speed = self.rate / real_spm
        path = record(self.out, self.name, {"kind": "measurement", "name": "steps_per_mm",
                                            "mm": f"{commanded:.3f}", "steps": round(pulses),
                                            "steps_per_mm": f"{real_spm:.2f}", "real_mm": f"{real:.3f}",
                                            "note": note})
        print(f"{round(pulses)} steps moved {real:.2f} mm (the program counts {commanded:.2f} mm): "
              f"{real_spm:.2f} steps per mm, not {self.steps_per_mm:g}; at {self.rate:g} steps/s the spec's "
              f"position.speed would be {speed:.3f} mm/s (now {self.bench.axis.speed:g}) -> {path}")

    def amount(self, text: str) -> float:
        """mm from '5', '5mm' or '800s' (steps)."""
        if text.endswith("s"):
            return float(text[:-1]) / self.steps_per_mm
        return float(text.removesuffix("mm"))

    def do(self, line: str) -> bool:
        """Run one command; False to quit."""
        words = shlex.split(line)
        if not words:
            return True
        first, rest = words[0].lower(), words[1:]
        try:
            if first in ("q", "quit", "exit"):
                return False
            if first[0] in "+-" and len(first) > 1:
                self.go(self.position() + self.amount(first))
            elif first == "to" and rest:
                self.go(self.amount(rest[0]))
            elif first == "mark" and rest:
                self.mark(rest[0], " ".join(rest[1:]))
            elif first == "zero":
                self.zero()
            elif first == "measured" and rest:
                self.measured(float(rest[0]), " ".join(rest[1:]))
            elif first == "home":
                self.home()
                print(self.where())
            elif first == "where":
                print(self.where())
            else:
                print(__doc__.split("Commands", 1)[1].split("The axis has", 1)[0].rstrip())
        except ValueError as e:
            print("not understood:", e)
        return True


def read_key() -> str:
    """The next key pressed from now on: up, down, left, right, or the character. Ctrl-C as ever."""
    try:
        import msvcrt
    except ImportError:                                 # not Windows
        import termios
        import tty
        fd = sys.stdin.fileno()
        before = termios.tcgetattr(fd)
        try:
            tty.setcbreak(fd)
            termios.tcflush(fd, termios.TCIFLUSH)
            key = sys.stdin.read(1)
            if key == "\x1b":
                return {"A": "up", "B": "down", "C": "right", "D": "left"}.get(sys.stdin.read(2)[1:], "")
            return key
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, before)
    while msvcrt.kbhit():
        msvcrt.getwch()
    key = msvcrt.getwch()
    if key == "\x03":
        raise KeyboardInterrupt
    if key in "\x00\xe0":
        return {"H": "up", "P": "down", "M": "right", "K": "left"}.get(msvcrt.getwch(), "")
    return key


def by_keys(jog: Jog, key=read_key, ask=input):
    """Jog with the arrow keys until q. A move's own messages are shown only when it did not end well."""
    size, leave = 1, False
    print("arrow down/up: move   right/left: bigger/smaller step   h: home   m: note the position   : a command   q: end")
    while True:
        print(f"\r{jog.where()}   step {KEY_STEPS[size]:g} {jog.unit}      ", end="", flush=True)
        pressed = key()
        if pressed == "q" and (leave or jog.position() < 0.5):
            print()
            return
        leave = pressed == "q"
        if leave:
            print(f"\nThe head is still {jog.position():.1f} {jog.unit} down: h homes it, q again leaves it there.")
        elif pressed in ("right", "left"):
            size = min(max(size + (1 if pressed == "right" else -1), 0), len(KEY_STEPS) - 1)
        elif pressed in ("down", "up", "h"):
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                way = KEY_STEPS[size] * (1 if pressed == "down" else -1)
                ok = jog.home() if pressed == "h" else jog.go(min(max(jog.position() + way, jog.minimum), jog.maximum))
            if not ok:
                print(f"\n{said.getvalue().rstrip()}\nThe move did not end well: stopped here.")
                return
        elif pressed == "m":
            if name := ask("\nname of this position: ").strip():
                jog.mark(name)
        elif pressed == ":":
            if not jog.do(ask("\njog> ")):
                return


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("module", nargs="?", help="the module's name, e.g. Filling: jog it with the arrow keys")
    parser.add_argument("--spec", default=str(SPECS / "filling.yaml"), help="module spec (its target names the Pi)")
    parser.add_argument("--target", default="pi")
    parser.add_argument("--host", help="default: the target's host in the spec")
    parser.add_argument("--user", help="SSH login (the watchdog's PWM off); default: the target's user")
    parser.add_argument("--port", type=int, default=PORT, help="the module's OPC UA port")
    parser.add_argument("--steps-per-mm", type=float, help="default: the step rate over the spec's speed")
    parser.add_argument("--out", type=Path, default=OUT, help="folder of the CSV (default calibration/)")
    parser.add_argument("--do", help="commands separated by ; instead of asking")
    args = parser.parse_args()
    if args.module:
        names = {load(path).module.lower(): path for path in SPECS.glob("*.yaml")}
        if args.module.lower() not in names:
            sys.exit(f"no module {args.module}: {', '.join(sorted(names))}")
        args.spec = str(names[args.module.lower()])
    bench = Bench(args)
    jog = Jog(bench, args.out, args.steps_per_mm)
    print(f"{bench.spec.module} on {bench.host}: {bench.axis.name}, {jog.steps_per_mm:g} steps per mm at "
          f"{jog.rate:g} steps/s ({bench.axis.speed:g} mm/s), {jog.minimum:g}..{jog.maximum:g} {jog.unit}")
    try:
        print("Occupy ->", bench.ua.call("Occupation/Occupy", SESSION))
        jog.ready()
        print(jog.where())
        if args.module and args.do is None:
            by_keys(jog)
            return
        lines = args.do.split(";") if args.do is not None else None
        while True:
            if lines is not None:
                if not lines:
                    break
                line = lines.pop(0)
            else:
                try:
                    line = input("jog> ")
                except (EOFError, KeyboardInterrupt):
                    print()
                    break
            if not all(jog.do(part) for part in line.split(";")):
                break
    except KeyboardInterrupt:
        print("The module was aborted: Reset it (python bench.py home) before the next jog")
    finally:
        try:
            print("Release ->", bench.ua.call("Occupation/Release", SESSION))
        except Exception as e:
            print("Release failed:", e)
        bench.ua.close()


if __name__ == "__main__":
    main()
