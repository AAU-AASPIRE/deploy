"""Bring the simulated modules to Execute and leave them free: release whoever holds one, Reset if it is not Idle, Start,
release. Run before a batch, and after a run that left a module occupied.

    python slice/prep_module.py
    python slice/prep_module.py --module filling
"""
from __future__ import annotations

import argparse
import uuid

import common
from modgen import load, spec_file
from modgen.library import STATES as M
from module_ua import ModuleUa


def prepare(name: str, host: str) -> None:
    ua = ModuleUa(common.MODULES[name].opcua, load(spec_file(name)).module, host=host)
    try:
        s = f"urn:uuid:{uuid.uuid4()}"        # who occupies a module is an IRI: the DMP writes it into the state store
        owner = ua.value("Occupation/OccupiedBy")
        if owner:
            print(name, "Release", owner, ua.call("Occupation/Release", owner))
        print(name, "Occupy", ua.call("Occupation/Occupy", s))
        if ua.value("Module/State") != M["Execute"]:
            if ua.value("Module/State") != M["Idle"]:
                print(name, "Reset", ua.call("Module/Reset", s))
                ua.expect("Module/State", M["Idle"], timeout=60)
            print(name, "Start", ua.call("Module/Start", s))
            ua.expect("Module/State", M["Execute"], timeout=10)
        print(name, "Release", ua.call("Occupation/Release", s))
        print(name, "state", ua.value("Module/State"), "owner", repr(ua.value("Occupation/OccupiedBy")))
    finally:
        ua.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--module", action="append", choices=common.MODULES, help="only this one (repeatable)")
    args = parser.parse_args(argv)
    for name in args.module or common.MODULES:
        prepare(name, args.host)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
