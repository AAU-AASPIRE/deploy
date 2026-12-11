"""The registration from the switch: each module's service, the switch port it is plugged into, and so its
place around the planar table, written to the module (aaspire-internal plan-module-service.md).

    python register.py                    # once: the modules, their ports, places and health
    python register.py --watch 5          # every 5 s, writing a module's place when it is new or moved
    python register.py --json             # the same as JSON, for a program
    python register.py --dry-run          # write nothing to the modules

The modules are found by their services (module_service/, port 8000, ``pi.py service``): every address of the
lab's subnet (``--scan``, default 172.20.100.0/24) and every Pi of the line's specs is asked for ``GET /``,
which answers with the module's name and its Pi's MAC. The switch's host table (switch.py) gives the port
each MAC is on, places.yaml the place each port is, and the place is written to the module with
``PUT /position``. A module whose port has no place is listed without one; a MAC the switch has not seen
lately (an idle port ages out after about five minutes) has no port.

Registering a module's AAS at the AAS server from its ``GET /aas`` (modreg's read, build, check, publish) is
the next step, not done here yet.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import os
from pathlib import Path
import sys
import time

import requests
import yaml

import switch

PLACES = Path(__file__).resolve().parent / "places.yaml"
SERVICE_PORT = 8000
SUBNET = "172.20.100.0/24"
YAW = {"south": 0.0, "east": 90.0, "north": 180.0, "west": -90.0}


def pose(table: dict, side: str, flyway: int) -> dict:
    """Where a module on ``side`` at ``flyway`` (from the base corner) meets the table's edge."""
    f = float(table["flyway"])
    width, height = table["columns"] * f, table["rows"] * f
    along = (flyway + 0.5) * f
    x, y = {"west": (0.0, along), "east": (width, along), "south": (along, 0.0), "north": (along, height)}[side]
    if along > (height if side in ("west", "east") else width):
        raise ValueError(f"flyway {flyway} is past the {side} side's end")
    return {"x": x, "y": y, "yaw": YAW[side]}


def places(path: Path = PLACES) -> tuple[dict, dict]:
    """The table and each port's place, with its pose."""
    found = yaml.safe_load(path.read_text(encoding="utf-8"))
    table = found["table"]
    return table, {port: {**place, "pose": pose(table, place["side"], place["flyway"])}
                   for port, place in (found.get("ports") or {}).items()}


def candidates(scan: str | None) -> list[str]:
    """The addresses to ask: the subnet's and the specs' Pis."""
    found = [str(a) for a in ipaddress.ip_network(scan).hosts()] if scan else []
    try:
        from modgen import SPECS, load
        for path in sorted(SPECS.glob("*.yaml")):
            pi = load(path).targets.get("pi")
            if pi is not None and pi.host not in found:
                found.append(pi.host)
    except Exception:                       # no specs here: the scan alone
        pass
    return found


def ask(host: str, path: str = "/", timeout: float = 1.0):
    try:
        answer = requests.get(f"http://{host}:{SERVICE_PORT}{path}", timeout=timeout)
        return answer.json() if answer.ok else None
    except (requests.RequestException, ValueError):
        return None


def services(hosts: list[str]) -> list[dict]:
    """Every host that answers as a module service, with its name and MAC."""
    with ThreadPoolExecutor(64) as pool:
        answers = list(pool.map(ask, hosts))
    return [{"host": h, "module": a.get("module"), "mac": a.get("mac")}
            for h, a in zip(hosts, answers) if isinstance(a, dict) and "endpoints" in a]


def register(found: list[dict], hosts_on_switch: list[dict], table: dict, by_port: dict, write: bool) -> list[dict]:
    """Each module's port and place; its place written to it when it has none or another."""
    port_of = {h["mac"]: h["port"] for h in hosts_on_switch}
    for m in found:
        m["port"] = port_of.get(m["mac"])
        place = by_port.get(m["port"])
        m["place"] = f"{place['side']} {place['flyway']}" if place else None
        m["written"] = False
        if place is None:
            continue
        position = {"port": m["port"], "side": place["side"], "flyway": place["flyway"], "pose": place["pose"],
                    "relative_to": [table["aas"], table["coordinate"]], "set_by": "register.py"}
        m["pose"] = place["pose"]
        now = ask(m["host"], "/position")
        same = now is not None and all(now.get(k) == position[k] for k in ("port", "side", "flyway", "pose"))
        if write and not same:
            requests.put(f"http://{m['host']}:{SERVICE_PORT}/position", json=position, timeout=3).raise_for_status()
            m["written"] = True
    return found


def with_health(found: list[dict]) -> list[dict]:
    with ThreadPoolExecutor(16) as pool:
        for m, h in zip(found, pool.map(lambda m: ask(m["host"], "/health", 5.0), found)):
            m["health"] = h["status"] if h else "no answer"
            m["problems"] = "; ".join(h["problems"]) if h else ""
            m["state"] = (h.get("module") or {}).get("state") if h else None
    return found


def once(args, sw, table, by_port) -> list[dict]:
    found = services(candidates(args.scan))
    found = register(found, sw.hosts(), table, by_port, write=not args.dry_run)
    return with_health(sorted(found, key=lambda m: m["host"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scan", default=SUBNET, help="the subnet to look for module services in ('' for the specs' Pis only)")
    parser.add_argument("--places", default=str(PLACES))
    parser.add_argument("--switch", default=os.environ.get("SWOS_HOST", switch.SWITCH))
    parser.add_argument("--watch", type=float, metavar="SECONDS")
    parser.add_argument("--dry-run", action="store_true", help="write nothing to the modules")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    table, by_port = places(Path(args.places))
    sw = switch.Switch(args.switch, os.environ.get("SWOS_USER", "admin"), os.environ.get("SWOS_PASSWORD", ""))
    keys = ["module", "host", "port", "place", "written", "health", "state", "problems"]
    while True:
        found = once(args, sw, table, by_port)
        print(json.dumps(found, indent=2) if args.json else switch.table(found, keys), flush=True)
        if not args.watch:
            return
        time.sleep(args.watch)
        print()


if __name__ == "__main__":
    sys.exit(main())
