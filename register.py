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

With ``--aas URL`` (the AAS environment, e.g. http://172.20.100.172:8081) the place is written to the module's
AAS too: its ModuleBase coordinate (Variables/Measurements/Coordinates) where the port is, relative to the planar
table's TableBase (modreg's frames.place), so the AAS's coordinates make one tree from the table to every
module's points, as the agents and the web UI read them. The base has the table's axes (no rotation), so the
module's points are given in them too, for the side it stands on: they are turned from the module's spec (its
own frame, modreg's frames.turn) and written beside the base, so a module plugged in on another side gets its
points again. The spec is the one whose Pi is the module's address (aseptic-line's, through modgen; building
it needs the aas-model modreg runs on). The module's AAS is the one its manifest names (``GET /aas``), the
table's the one with the idShort places.yaml gives.

Registering a module's whole AAS at the AAS server from its ``GET /aas`` (modreg's read, build, check, publish)
is the next step, not done here yet.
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
# How far a module on each side is turned from one on the south side (modreg's frames.FACING).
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
    """Where the base of a module on ``side`` at ``flyway`` is: the corner of its footprint nearest the
    table's base (the least X and Y), with the table's axes, so its yaw is 0 (since 16 Dec 2026; before, its
    outer right corner, turned with the module)."""
    at = front(table, side, flyway)
    f = float(table["flyway"])
    w, d = footprint(table)
    along = (flyway + 0.5) * f
    x, y = {"west": (-d, along - w / 2), "east": (at["x"], along - w / 2),
            "south": (along - w / 2, -d), "north": (along - w / 2, at["y"])}[side]
    return {"x": x + 0.0, "y": y + 0.0, "yaw": 0.0}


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


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def table_id(aas: str, table: dict) -> str | None:
    """The id of the planar table's AAS on the server: the one with the idShort places.yaml names."""
    answer = requests.get(f"{aas}/shells", params={"idShort": table["aas"]}, timeout=10)
    answer.raise_for_status()
    found = [s for s in answer.json().get("result", []) if s.get("idShort") == table["aas"]]
    return found[0]["id"] if found else None


def own_frame(host: str) -> dict | None:
    """The module's AAS as its spec describes it, its points in its own frame: the spec whose Pi is ``host``;
    None if there is none or it cannot be built here."""
    try:
        from modgen import SPECS, load
        from modreg import model, profile as profiles
        for path in sorted(SPECS.glob("*.yaml")):
            spec = load(path)
            pi = spec.targets.get("pi")
            if pi is not None and pi.host == host:
                return model.build(profiles.describe_all(spec, "pi")[0])
    except Exception:                                       # no specs, or another aas-model
        return None
    return None


def place_in_aas(aas: str, shell: str, table: str, coordinate: str, pose: dict, own: dict | None = None,
                 facing: float = 0.0, size: tuple[float, float] = (240.0, 240.0)) -> str:
    """The module's ModuleBase in its AAS (``shell``, on the server ``aas``) put at ``pose`` relative to
    the table's (``table``) ``coordinate``, and with ``own`` (its AAS from its spec) its points relative to
    the base turned for a module turned by ``facing`` with the footprint ``size``; what was done: written,
    already there, or why not."""
    from modreg.frames import VALUES, coordinates, place, turn       # aaspire-tools, beside this repository

    variables = f"{shell}/submodels/Variables"
    url = f"{aas}/submodels/{b64(variables)}/submodel-elements/Measurements.Coordinates."
    answer = requests.get(url + "ModuleBase", timeout=10)
    if answer.status_code == 404:
        return "no ModuleBase"
    answer.raise_for_status()
    element = answer.json()
    env = {"assetAdministrationShells": [{"idShort": "", "id": shell, "assetInformation": {}}],
           "submodels": [{"idShort": "Variables", "id": variables, "submodelElements": [
               {"idShort": "Measurements", "value": [{"idShort": "Coordinates", "value": [element]}]}]}]}
    where = SimpleNamespace(x=pose["x"], y=pose["y"], z=0.0, rx=0.0, ry=0.0, rz=pose["yaw"])
    wanted = {"ModuleBase": coordinates(place(env, "ModuleBase", (table, coordinate), where))["ModuleBase"]}
    if own is not None:
        for name, turned in coordinates(turn(own, facing, *size)).items():
            if name != "ModuleBase" and turned != coordinates(own)[name]:
                wanted[name] = turned
    written = 0
    for name, target in wanted.items():
        if name == "ModuleBase":
            now = element
        else:
            answer = requests.get(url + name, timeout=10)
            if answer.status_code == 404:
                continue                                    # the server's AAS has no such point
            answer.raise_for_status()
            now = answer.json()
            target = _with_values(now, target, VALUES)
        if json.dumps(target, sort_keys=True) != json.dumps(now, sort_keys=True):
            requests.put(url + name, json=target, timeout=10).raise_for_status()
            written += 1
    return f"written ({written})" if written else "there"


def _with_values(element: dict, source: dict, names) -> dict:
    """``element`` with the values ``names`` (X ... Yaw) of ``source``."""
    values = {e["idShort"]: e.get("value") for e in source.get("value", []) if e.get("idShort") in names}
    return {**element, "value": [{**e, "value": values[e["idShort"]]} if e.get("idShort") in values else e
                                 for e in element.get("value", [])]}


def module_aas(manifest) -> str | None:
    """The id of the module's own AAS, from its service's manifest (``GET /aas``)."""
    profiles = manifest.get("profiles", []) if isinstance(manifest, dict) else []
    return next((p["id"] for p in profiles if p.get("aas_type") == "Module" and p.get("id")), None)


def register(found: list[dict], hosts_on_switch: list[dict], table: dict, by_port: dict, write: bool,
             aas: tuple[str, str] | None = None) -> list[dict]:
    """Each module's port and place; its place written to it when it has none or another, and with ``aas``
    (the AAS environment's URL, the table's AAS id) to its AAS's ModuleBase."""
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
        if write and aas:
            shell = module_aas(ask(m["host"], "/aas", 5.0))
            try:
                m["aas"] = place_in_aas(aas[0], shell, aas[1], table["coordinate"], place["pose"], own_frame(m["host"]),
                                        YAW[place["side"]], footprint(table)) if shell else "no manifest"
            except (requests.RequestException, KeyError, TypeError) as error:
                m["aas"] = f"failed: {error}"
    return found


def with_health(found: list[dict]) -> list[dict]:
    with ThreadPoolExecutor(16) as pool:
        for m, h in zip(found, pool.map(lambda m: ask(m["host"], "/health", 5.0), found)):
            m["health"] = h["status"] if h else "no answer"
            m["problems"] = "; ".join(h["problems"]) if h else ""
            m["state"] = (h.get("module") or {}).get("state") if h else None
    return found


def once(args, sw, table, by_port, aas=None) -> list[dict]:
    found = services(candidates(args.scan))
    found = register(found, sw.hosts(), table, by_port, write=not args.dry_run, aas=aas)
    return with_health(sorted(found, key=lambda m: m["host"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--scan", default=SUBNET, help="the subnet to look for module services in ('' for the specs' Pis only)")
    parser.add_argument("--places", default=str(PLACES))
    parser.add_argument("--switch", default=os.environ.get("SWOS_HOST", switch.SWITCH))
    parser.add_argument("--watch", type=float, metavar="SECONDS")
    parser.add_argument("--dry-run", action="store_true", help="write nothing to the modules")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--aas", default=os.environ.get("AAS_URL"), metavar="URL",
                        help="also put each module's ModuleBase in its AAS on this AAS environment")
    args = parser.parse_args(argv)
    table, by_port = places(Path(args.places))
    aas = None
    if args.aas:
        found = table_id(args.aas, table)
        if found is None:
            sys.exit(f"{args.aas} has no AAS {table['aas']}: the modules' bases need the table's to be relative to")
        aas = (args.aas, found)
    sw = switch.Switch(args.switch, os.environ.get("SWOS_USER", "admin"), os.environ.get("SWOS_PASSWORD", ""))
    keys = ["module", "host", "port", "place", "written", *(["aas"] if aas else []), "health", "state", "problems"]
    while True:
        found = once(args, sw, table, by_port, aas)
        print(json.dumps(found, indent=2) if args.json else switch.table(found, keys), flush=True)
        if not args.watch:
            return
        time.sleep(args.watch)
        print()


if __name__ == "__main__":
    sys.exit(main())
