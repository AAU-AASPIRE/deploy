"""The registration from the switch: each module's service, the switch port it is plugged into, and so its
place around the planar table, written to the module (aaspire-internal plan-module-service.md).

    python register.py                    # once: the modules, their ports, places and health
    python register.py --watch 5          # every 5 s, writing a module's place when it is new or moved
    python register.py --json             # the same as JSON, for a program
    python register.py --dry-run          # write nothing to the modules
    python register.py --watch 5 --aas http://172.20.100.172:8081 --state registration.json
                                          # ... and keep the modules' AASs in step (reconcile.py)

The modules are found by their services (module_service/, port 8000, ``pi.py service``): every address of the
lab's subnet (``--scan``, default 172.20.100.0/24), every Pi of the line's specs and every module service that
announces itself by mDNS (``_aaspire-module._tcp``, the module service does) is asked for ``GET /``, which answers with the module's name and its Pi's MAC. The switch's host table (switch.py) gives the port
each MAC is on, places.yaml the place each port is, and the place is written to the module with
``PUT /position``. A module whose port has no place is listed without one; a MAC the switch has not seen
lately (an idle port ages out after about five minutes) has no port.

A host that serves several modules (modpy's robot modules on the research server) answers ``GET /`` with
``modules``, each module's service at ``/modules/<Module>/``. A robot module stands where its robot is
bolted, whatever port the host is on: its place is fixed in places.yaml (``fixed``: the robot and the module's base).

With ``--aas URL`` (the AAS environment, e.g. http://172.20.100.172:8081) the place is written to the module's
AAS too: its ModuleBase coordinate (Variables/Measurements/Coordinates) where the port is, relative to the planar
table's TableBase (modreg's frames.place), so the AAS's coordinates make one tree from the table to every
module's points, as the agents and the web UI read them. The base turns with the module and its points are
translations from it, so a module plugged in elsewhere needs only its base written. The module's AAS is the
one its manifest names (``GET /aas``), the table's the one with the idShort places.yaml gives.

With ``--aas`` the modules' AASs are kept in step with what is plugged in too (reconcile.py): each module known
by its asset, its AASs published from its manifest (``GET /aas``) when the server lacks them or the manifest
changed, a stale AAS of the same asset removed, its Registration (Variables) marked connected with its port and
place, or disconnected when its service has not answered for ``--grace`` seconds. Its AASs stay when it is
disconnected; they are removed after ``--forget`` days disconnected, or with ``--remove``. What registration
knows is kept in ``--state`` (a JSON file).
"""
from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import math
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import requests
import yaml

import switch

PLACES = Path(__file__).resolve().parent / "places.yaml"
SERVICE_PORT = 8000
SUBNET = "172.20.100.0/24"
# Which way a module's front faces on each side (the Configurator's perimeter headings).
YAW = {"south": 0.0, "east": 90.0, "north": 180.0, "west": -90.0}


def front(table: dict, side: str, flyway: int) -> dict:
    """Where a module on ``side`` at ``flyway`` (from the base corner) meets the table's edge: the middle of
    its front, and its heading."""
    f = float(table["flyway"])
    width, height = table["columns"] * f, table["rows"] * f
    along = (flyway + 0.5) * f
    x, y = {"west": (0.0, along), "east": (width, along), "south": (along, 0.0), "north": (along, height)}[side]
    if along > (height if side in ("west", "east") else width):
        raise ValueError(f"flyway {flyway} is past the {side} side's end")
    return {"x": x, "y": y, "yaw": YAW[side]}


def footprint(table: dict) -> tuple[float, float]:
    """A module's width along its front and depth towards the table (places.yaml's ``module``; one flyway
    each by default, until the modules are measured)."""
    size = table.get("module") or {}
    return float(size.get("width", table["flyway"])), float(size.get("depth", table["flyway"]))


def pose(table: dict, side: str, flyway: int) -> dict:
    """Where the base of a module on ``side`` at ``flyway`` is: its back right corner, seen from the module
    towards the table, turned with the module so that X points towards the table and Y to its left (since
    15 Dec 2026, the user's choice). Seen from the module the corner is W/2 to the right of its front's
    middle and D back; the base's yaw is the front's heading plus 90."""
    at = front(table, side, flyway)
    w, d = footprint(table)
    u, v = w / 2, -d
    a = math.radians(at["yaw"])
    yaw = (at["yaw"] + 90.0) % 360.0
    return {"x": round(at["x"] + u * math.cos(a) - v * math.sin(a), 6) + 0.0,
            "y": round(at["y"] + u * math.sin(a) + v * math.cos(a), 6) + 0.0,
            "yaw": (yaw - 360.0 if yaw > 180.0 else yaw) + 0.0}


def place_name(side: str, flyway: int) -> str:
    """The place as the web UI and the line's AAS name it: W2, the west side's second from the base corner."""
    return f"{side[0].upper()}{flyway + 1}"


def places(path: Path = PLACES) -> tuple[dict, dict]:
    """The table and each port's place, with its pose."""
    found = yaml.safe_load(path.read_text(encoding="utf-8"))
    table = found["table"]
    return table, {port: {**place, "pose": pose(table, place["side"], place["flyway"])}
                   for port, place in (found.get("ports") or {}).items()}


def fixed_places(path: Path = PLACES) -> dict:
    """The modules whose place does not follow a port (the robot modules): module -> robot and pose."""
    found = yaml.safe_load(path.read_text(encoding="utf-8"))
    return {module: {"robot": place.get("robot"), "pose": {k: float(v) for k, v in place["pose"].items()}}
            for module, place in (found.get("fixed") or {}).items()}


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
    """Every module service, with its module's name, its host's MAC and its path on the host (a host that
    serves several modules has one service per module, at /modules/<Module>)."""
    with ThreadPoolExecutor(64) as pool:
        answers = list(pool.map(ask, hosts))
    found = []
    for h, a in zip(hosts, answers):
        if not (isinstance(a, dict) and "endpoints" in a):
            continue
        if a.get("module") is None and a.get("modules"):
            found += [{"host": h, "module": name, "mac": a.get("mac"), "path": f"/modules/{name}"} for name in a["modules"]]
        else:
            found.append({"host": h, "module": a.get("module"), "mac": a.get("mac"), "path": ""})
    return found


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def table_id(aas: str, table: dict) -> str | None:
    """The id of the planar table's AAS on the server: the one with the idShort places.yaml names."""
    answer = requests.get(f"{aas}/shells", params={"idShort": table["aas"]}, timeout=10)
    answer.raise_for_status()
    found = [s for s in answer.json().get("result", []) if s.get("idShort") == table["aas"]]
    return found[0]["id"] if found else None


def place_in_aas(aas: str, shell: str, table: str, coordinate: str, pose: dict) -> str:
    """The module's ModuleBase in its AAS (``shell``, on the server ``aas``) put at ``pose`` relative to
    the table's (``table``) ``coordinate``; what was done: written, already there, or why not."""
    from modreg.frames import coordinates, place          # aaspire-tools, beside this repository

    variables = f"{shell}/submodels/Variables"
    url = f"{aas}/submodels/{b64(variables)}/submodel-elements/Measurements.Coordinates.ModuleBase"
    answer = requests.get(url, timeout=10)
    if answer.status_code == 404:
        return "no ModuleBase"
    answer.raise_for_status()
    element = answer.json()
    env = {"assetAdministrationShells": [{"idShort": "", "id": shell, "assetInformation": {}}],
           "submodels": [{"idShort": "Variables", "id": variables, "submodelElements": [
               {"idShort": "Measurements", "value": [{"idShort": "Coordinates", "value": [element]}]}]}]}
    where = SimpleNamespace(x=pose["x"], y=pose["y"], z=0.0, rx=0.0, ry=0.0, rz=pose["yaw"])
    placed = coordinates(place(env, "ModuleBase", (table, coordinate), where))["ModuleBase"]
    if json.dumps(placed, sort_keys=True) == json.dumps(element, sort_keys=True):
        return "there"
    requests.put(url, json=placed, timeout=10).raise_for_status()
    return "written"


class Packages:
    """The modules' AASX files (``GET /aas`` of their services), each fetched again only when it changed (its ETag)."""

    def __init__(self):
        self.had: dict[tuple[str, str], tuple[str | None, object]] = {}        # by host and path: its ETag, what it held

    def get(self, m: dict, timeout: float = 15.0):
        """The module's AASs and their files (modreg's ``aasx.Package``); None if it did not answer or has none."""
        from modreg.aasx import NotAPackage, read          # aaspire-tools, beside this repository
        from reconcile import Manifest

        key = (m["host"], m.get("path", ""))
        tag, held = self.had.get(key, (None, None))
        try:
            answer = requests.get(f"http://{key[0]}:{SERVICE_PORT}{key[1]}/aas", timeout=timeout,
                                  headers={"If-None-Match": tag} if tag else {})
            if answer.status_code == 304:
                return held
            if not answer.ok:
                return None
            if "json" in answer.headers.get("Content-Type", ""):       # a module service from before the AASX files
                return Manifest.of(answer.json())
            held = read(answer.content)
        except NotAPackage as error:                        # said once, for as long as the file stays the same
            print(f"{m['module']}: {error}", file=sys.stderr, flush=True)
            held = None
        except (requests.RequestException, ValueError):
            return None
        self.had[key] = (answer.headers.get("ETag"), held)
        return held


def one_address(found: list[dict], kept: dict) -> list[dict]:
    """Each module once: a Pi on the cable and on Wi-Fi answers at two addresses, with the same MAC. The address it
    had (``kept``) stays for as long as it answers there, so the module's AAS does not change at every pass."""
    by_module: dict[tuple, list[dict]] = {}
    for m in found:
        by_module.setdefault((m["mac"] or m["host"], m["module"], m.get("path", "")), []).append(m)
    chosen = []
    for key, same in by_module.items():
        chosen.append(next((m for m in same if m["host"] == kept.get(key)), same[0]))
        kept[key] = chosen[-1]["host"]
    return chosen


def register(found: list[dict], hosts_on_switch: list[dict], table: dict, by_port: dict, write: bool,
             fixed: dict | None = None) -> list[dict]:
    """Each module's port and place (a port's, or its fixed one), and its place written to it when it has none
    or another (to its AAS: reconcile.py)."""
    port_of = {h["mac"]: h["port"] for h in hosts_on_switch}
    for m in found:
        path = m.get("path", "")
        m["port"] = port_of.get(m["mac"])
        m["written"] = False
        if (where := (fixed or {}).get(m["module"])) is not None:
            m["place"] = where["robot"] or "fixed"
            position = {"robot": where["robot"], "pose": where["pose"],
                        "relative_to": [table["aas"], table["coordinate"]], "set_by": "register.py"}
            keys = ("robot", "pose")
        elif (place := by_port.get(m["port"])) is not None:
            m["place"] = f"{place['side']} {place['flyway']}"
            m["installed"] = place_name(place["side"], place["flyway"])
            position = {"port": m["port"], "side": place["side"], "flyway": place["flyway"], "pose": place["pose"],
                        "relative_to": [table["aas"], table["coordinate"]], "set_by": "register.py"}
            keys = ("port", "side", "flyway", "pose")
        else:
            m["place"] = None
            continue
        m["pose"] = position["pose"]
        now = ask(m["host"], f"{path}/position")
        same = now is not None and all(now.get(k) == position[k] for k in keys)
        if write and not same:
            try:
                requests.put(f"http://{m['host']}:{SERVICE_PORT}{path}/position", json=position, timeout=3).raise_for_status()
                m["written"] = True
            except requests.RequestException as error:      # it went down since it answered: the next pass tells
                print(f"{m['module']}: its place was not written ({type(error).__name__})", file=sys.stderr, flush=True)
    return found


def with_health(found: list[dict]) -> list[dict]:
    with ThreadPoolExecutor(16) as pool:
        for m, h in zip(found, pool.map(lambda m: ask(m["host"], f"{m.get('path', '')}/health", 5.0), found)):
            m["health"] = h["status"] if h else "no answer"
            m["problems"] = "; ".join(h["problems"]) if h else ""
            m["state"] = (h.get("module") or {}).get("state") if h else None
    return found


def switch_hosts(sw) -> list[dict]:
    """The switch's host table, with the last port of every address it no longer lists: it forgets some for a few
    seconds when a link goes down, and may not answer at all. A module moved elsewhere is listed at its new port;
    one that went away does not answer, whatever port it had."""
    known = sw.__dict__.setdefault("known_hosts", {})
    try:
        known.update({h["mac"]: h for h in sw.hosts()})
    except (requests.RequestException, OSError, ValueError) as error:
        print(f"the switch did not answer ({type(error).__name__}): its last host table is used", file=sys.stderr, flush=True)
    return list(known.values())


def once(args, sw, table, by_port, reconciler=None, announced=(), packages: Packages | None = None) -> list[dict]:
    hosts = candidates(args.scan)
    hosts += [h for h in announced if h not in hosts]
    found = sorted(services(hosts), key=lambda m: (m["host"], m.get("path", "")))
    found = one_address(found, sw.__dict__.setdefault("addresses", {}))
    found = register(found, switch_hosts(sw), table, by_port, write=not args.dry_run, fixed=fixed_places(Path(args.places)))
    if reconciler is not None:
        with ThreadPoolExecutor(16) as pool:
            delivered = dict(enumerate(pool.map((packages or Packages()).get, found)))
        for event in reconciler.run(found, delivered, time.time()):
            print(f"{event['module']}: {', '.join(event['done'])}", flush=True)
    return with_health(found)


class Announced:
    """The hosts whose module services announce themselves by mDNS (``_aaspire-module._tcp``), as they come and
    go; nothing without zeroconf."""
    TYPE = "_aaspire-module._tcp.local."

    def __init__(self):
        self.hosts: dict[str, str] = {}
        try:
            from zeroconf import ServiceBrowser, Zeroconf
        except ImportError:
            self.zeroconf = None
            return
        self.zeroconf = Zeroconf()
        self.browser = ServiceBrowser(self.zeroconf, self.TYPE, handlers=[self.changed])

    def changed(self, zeroconf, service_type, name, state_change):
        from zeroconf import ServiceStateChange
        if state_change is ServiceStateChange.Removed:
            self.hosts.pop(name, None)
            return
        info = zeroconf.get_service_info(service_type, name, timeout=3000)
        if info and info.parsed_addresses():
            self.hosts[name] = info.parsed_addresses()[0]

    def __iter__(self):
        return iter(list(self.hosts.values()))

    def close(self):
        if self.zeroconf is not None:
            self.zeroconf.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scan", default=SUBNET, help="the subnet to look for module services in ('' for the specs' Pis only)")
    parser.add_argument("--places", default=str(PLACES))
    parser.add_argument("--switch", default=os.environ.get("SWOS_HOST", switch.SWITCH))
    parser.add_argument("--watch", type=float, metavar="SECONDS")
    parser.add_argument("--dry-run", action="store_true", help="write nothing to the modules")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--aas", default=os.environ.get("AAS_URL"), metavar="URL",
                        help="also keep the modules' AASs on this AAS environment in step (reconcile.py)")
    parser.add_argument("--state", default=os.environ.get("REGISTRATION_STATE"), metavar="FILE",
                        help="what registration knows, kept across restarts (with --aas)")
    parser.add_argument("--grace", type=float, default=30.0, metavar="SECONDS",
                        help="a module not answering this long is disconnected")
    parser.add_argument("--forget", type=float, default=7.0, metavar="DAYS",
                        help="a module disconnected this long has its AASs removed (0: never)")
    parser.add_argument("--remove", nargs="+", metavar="AAS",
                        help="remove these AASs (id or idShort) with their submodels from --aas, and stop")
    parser.add_argument("--changes", action="store_true", help="with --watch: show the table only when it changed")
    parser.add_argument("--no-mdns", action="store_true", help="do not listen for the modules' announcements")
    args = parser.parse_args(argv)
    table, by_port = places(Path(args.places))
    reconciler = None
    if args.aas:
        from modreg.service import AasServer
        from reconcile import Ledger, Reconciler
        found = table_id(args.aas, table)
        if found is None and not args.remove:
            sys.exit(f"{args.aas} has no AAS {table['aas']}: the modules' bases need the table's to be relative to")
        reconciler = Reconciler(AasServer(args.aas, timeout=30), Ledger(args.state), (args.aas, found),
                                table["coordinate"], args.grace, args.forget * 86400.0 if args.forget else None)
        if args.remove:
            print("\n".join(reconciler.remove(args.remove)))
            return 0
        if args.dry_run:
            reconciler = None                       # writes nothing
    sw = switch.Switch(args.switch, os.environ.get("SWOS_USER", "admin"), os.environ.get("SWOS_PASSWORD", ""))
    keys = ["module", "host", "port", "place", "written", *(["aas"] if reconciler else []), "health", "state", "problems"]
    announced = () if args.no_mdns else Announced()
    shown, packages = None, Packages()
    try:
        while True:
            try:
                found = once(args, sw, table, by_port, reconciler, announced, packages)
            except (requests.RequestException, RuntimeError, OSError) as error:
                if not args.watch:
                    raise
                print(f"this pass failed, the next one goes on: {error}", file=sys.stderr, flush=True)
                time.sleep(args.watch)
                continue
            text = json.dumps(found, indent=2) if args.json else switch.table(found, keys)
            if text != shown or not args.changes:          # --changes: a table only when it changed
                print(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}" if args.changes else text, flush=True)
                shown = text
            if not args.watch:
                return 0
            time.sleep(args.watch)
            if not args.changes:
                print()
    finally:
        if announced:
            announced.close()


if __name__ == "__main__":
    sys.exit(main())
