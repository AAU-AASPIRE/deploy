"""Two clients Occupy the simulated filling module at once: the second call is queued until the first is
answered (forte-runtime patch 0010), so one is accepted and the other refused with NotPermitted; then
the owner releases.

    python slice/two_occupy.py
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import time

import common  # noqa: F401  (paths)
from modgen import load, spec_file
from module_ua import ModuleUa


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4840)
    args = parser.parse_args(argv)
    spec = load(spec_file("filling"))
    uas = [ModuleUa(args.port, spec.module, host=args.host) for _ in range(2)]
    try:
        with ThreadPoolExecutor(2) as pool:
            t0 = time.monotonic()
            futures = [pool.submit(ua.call, "Occupation/Occupy", s) for ua, s in zip(uas, ("a", "b"))]
            print([f.result() for f in futures], round(time.monotonic() - t0, 2), "s")
        owner = uas[0].value("Occupation/OccupiedBy")
        print("owner", owner, "release", uas[0].call("Occupation/Release", owner))
    finally:
        for ua in uas:
            ua.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
