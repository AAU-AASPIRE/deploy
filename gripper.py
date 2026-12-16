"""Open and close the robots' grippers by hand through their ESP32, to test them and time them: the same
link the robot modules use (modpy's ``TcpLink``). Only with someone at the robot and nothing held.

    python gripper.py messages                 # each gripper's pins and messages; sends nothing
    python gripper.py open 3                   # gripper 3 open (asks first)
    python gripper.py close 3 --yes            # without asking
    python gripper.py cycle 1 --times 3 --hold 2       # close, wait, open, wait, three times
    python gripper.py close 3 --dry-run        # what it would send

The lab's ESP32 (172.20.100.167:9001, ``--host``, ``--port``) takes lines ``SET <pin> <0|1>`` and answers
each with a line. Each gripper's valve has a pair of pins: close turns the first off, then the second
on; open the reverse (the student group's gripper_interface.py, 16 Dec 2026). Nothing is sent when the
connection opens, and only the gripper named is sent to: a gripper holding a container keeps it.

The answer says the ESP32 switched its pins, not that the gripper moved: watch it, and write down the
time it takes to open and to close, the specs' ``settle``.
"""
from __future__ import annotations

import argparse
import sys
import threading
import time

from modpy.devices import TcpLink

HOST, PORT = "172.20.100.167", 9001

# Gripper -> its pins (close: first off, second on; open: second off, first on).
PINS = {1: (2, 11), 2: (8, 0), 3: (6, 4)}


def message(gripper: int, what: str) -> str:
    """The lines that open or close ``gripper``, the one pin off before the other on."""
    first, second = PINS[gripper]
    if what == "close":
        return f"SET {first} 0\nSET {second} 1\n"
    if what == "open":
        return f"SET {second} 0\nSET {first} 1\n"
    raise ValueError(f"open or close, not {what!r}")


def send(link: TcpLink, key: str, text: str, timeout: float) -> tuple[float, list[str]]:
    """Send ``text`` and wait for its answer: the seconds it took and the answer's lines."""
    done = threading.Event()
    start = time.monotonic()
    link.send(key, text.encode("ascii"), lambda _key: done.set())
    if not done.wait(timeout):
        raise TimeoutError(f"{key}: no answer within {timeout:.1f} s")
    return time.monotonic() - start, list(link.answers)


def shown(text: str) -> str:
    return " | ".join(text.strip().splitlines())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["messages", "open", "close", "cycle"])
    parser.add_argument("gripper", nargs="?", type=int, choices=sorted(PINS))
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--times", type=int, default=1, help="cycle: how many close-open cycles")
    parser.add_argument("--hold", type=float, default=2.0, help="cycle: seconds after each close and open")
    parser.add_argument("--timeout", type=float, default=3.0, help="seconds to wait for an answer")
    parser.add_argument("--yes", action="store_true", help="send without asking")
    parser.add_argument("--dry-run", action="store_true", help="show what would be sent; send nothing")
    args = parser.parse_args(argv)

    if args.command == "messages":
        for g, (first, second) in PINS.items():
            print(f"gripper {g}: pins {first}, {second}   close: {shown(message(g, 'close'))}   "
                  f"open: {shown(message(g, 'open'))}")
        return 0
    if args.gripper is None:
        parser.error(f"{args.command}: which gripper ({', '.join(map(str, PINS))})")

    steps = [args.command] if args.command != "cycle" else ["close", "open"] * args.times
    target = f"{args.host}:{args.port}"
    if args.dry_run:
        for what in steps:
            print(f"would send to {target}, gripper {args.gripper} {what}: {shown(message(args.gripper, what))}")
        return 0
    if not args.yes:
        plan = args.command if args.command != "cycle" else f"close and open {args.times} times"
        answer = input(f"Gripper {args.gripper} {plan} through {target}: is it free and nothing in it? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("nothing sent")
            return 1

    link = TcpLink(f"esp {target}", args.host, args.port, timeout=args.timeout, stale=args.timeout)
    try:
        for i, what in enumerate(steps):
            text = message(args.gripper, what)
            seconds, answers = send(link, f"gripper {args.gripper} {what}", text, args.timeout + 1.0)
            print(f"gripper {args.gripper} {what}: sent {shown(text)}, answered {answers} in {seconds * 1000:.0f} ms")
            if args.command == "cycle" and i < len(steps) - 1:
                time.sleep(args.hold)
    except TimeoutError as e:
        print(e, file=sys.stderr)
        return 2
    finally:
        link.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
