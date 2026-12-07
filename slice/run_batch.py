"""Run a batch of the published process on bt-controller and wait until it ends: Reset, Start with the
Process AAS, Quantity and Instances, then poll /health.

    python slice/run_batch.py                       # 2 units, 2 at once
    python slice/run_batch.py --quantity 4 --instances 2
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request

import common


def post(url: str, body: dict | None = None) -> str:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=30).read().decode()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--controller", default=common.CONTROLLER)
    parser.add_argument("--process", default=common.PROCESS)
    parser.add_argument("--quantity", type=int, default=2)
    parser.add_argument("--instances", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=600, help="seconds")
    args = parser.parse_args(argv)
    print("Reset", post(f"{args.controller}/operations/Reset"))
    time.sleep(2)
    print("Start", post(f"{args.controller}/operations/Start",
                        {"Process": args.process, "Quantity": args.quantity, "Instances": args.instances}))
    deadline, status = time.monotonic() + args.timeout, ""
    while time.monotonic() < deadline:
        time.sleep(3)
        status = urllib.request.urlopen(f"{args.controller}/health", timeout=10).read().decode()
        if any(s in status for s in ("COMPLETE", "STOPPED", "ABORTED")):
            break
    print(status)
    return 0 if "COMPLETE" in status else 1


if __name__ == "__main__":
    raise SystemExit(main())
