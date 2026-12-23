"""Bring the simulated filling module to Execute and leave it free: release whoever holds it, Reset if it is
not Idle, Start, release. Run before a batch, and after a run that left the module occupied.

    python slice/prep_module.py
"""
from __future__ import annotations

import argparse

import common  # noqa: F401  (paths)
from modgen import load, spec_file
from modgen.library import STATES as M
from module_ua import ModuleUa


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4840)
    args = parser.parse_args(argv)
    spec = load(spec_file("filling"))
    ua = ModuleUa(args.port, spec.module, host=args.host)
    try:
        s = "prep"
        owner = ua.value("Occupation/OccupiedBy")
        if owner:
            print("Release", owner, ua.call("Occupation/Release", owner))
        print("Occupy", ua.call("Occupation/Occupy", s))
        if ua.value("Module/State") != M["Execute"]:
            if ua.value("Module/State") != M["Idle"]:
                print("Reset", ua.call("Module/Reset", s))
                ua.expect("Module/State", M["Idle"], timeout=30)
            print("Start", ua.call("Module/Start", s))
            ua.expect("Module/State", M["Execute"], timeout=10)
        print("Release", ua.call("Occupation/Release", s))
        print("state", ua.value("Module/State"), "owner", repr(ua.value("Occupation/OccupiedBy")))
    finally:
        ua.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
