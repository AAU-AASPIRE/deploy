"""Is the line ready for a run? Asks every part and changes nothing: the servers, the DMP's mappings, each module
(there, homed, in Execute, its program the one its AAS describes), the orders left open, and, while the agents run, the
line's state, the stock, the shuttles out of service and the vials still on shuttles. Between two runs of the demo:

    python ready.py                                          # a table; ends with 1 while something is to be done
    python ready.py --without Loading Unloading Scrapping Inspection        # a run without them
    python ready.py --before-agents                          # before the agents start: that they do not run is right
    python ready.py --wait                                   # again every 5 s until all is well, and how long that took

From any computer in the lab's network. What it cannot see: vials standing in the nests and on the shuttles after the
agents were stopped, the magazine of stoppers, and whether somebody is at the emergency stop.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import sys
import time

import requests

import lab_server
import register

SERVER = "172.20.100.172"
OK, TODO, LEFT_OUT = "ok", "TO DO", "left out"
OPEN = ("Released", "InProduction", "Interrupted")
ON_THE_SERVER_ONLY = ("MongoDB", "State store")
RUNNING = ("Idle", "Execute")               # the states the line can take an order in, or be started from

Row = tuple[str, str, str]                  # the part, how it is, what is to be known or done


def get(url: str, timeout: float = 8.0):
    """The JSON a part answers, or None."""
    try:
        answer = requests.get(url, timeout=timeout)
        return answer.json() if answer.ok else None
    except (requests.RequestException, ValueError):
        return None


def servers(host: str) -> list[Row]:
    """The stack's servers, those lab_server.py checks after a deploy; the ones that answer on the server alone (the
    journal's MongoDB, the state store) only when asked there."""
    checks = [c for c in lab_server.CHECKS if host == "localhost" or c[0] not in ON_THE_SERVER_ONLY]

    def answers(check) -> Row | None:
        name, url, good = check
        well, said = lab_server.answers(url.replace("localhost", host).replace("HOST", host), good)
        return None if well else (name, TODO, f"does not answer as it should ({said}): lab_server.py status on the server")
    with ThreadPoolExecutor(8) as pool:
        bad = [row for row in pool.map(answers, checks) if row]
    return bad or [("Servers", OK, f"all {len(checks)} answer")]


def dmp(status: dict | None) -> Row:
    if status is None:
        return "DMP", TODO, "does not answer"
    count = status.get("installedMappings", 0)
    wrong = {k: status.get(f"{k}Mappings") for k in ("failed", "blocked", "stale", "overflow") if status.get(f"{k}Mappings")}
    if status.get("ready") and status.get("converged") and not wrong:
        return "DMP", OK, f"{count} mappings live"
    return "DMP", TODO, f"{status.get('state')}, {count} mappings live" + "".join(f", {n} {k}" for k, n in wrong.items())


def child(element: dict | None, id_short: str):
    held = (element or {}).get("submodelElements", (element or {}).get("value"))
    return next((e for e in held if e.get("idShort") == id_short), None) if isinstance(held, list) else None


def built_skills(skills: dict | None) -> list[str]:
    """The skills a module's AAS says its program has."""
    return [e["idShort"] for e in (skills or {}).get("submodelElements", []) if isinstance(e.get("value"), list)
            and (child(e, "Deployment") or {}).get("value") == "Built"]


def module(name: str, health: dict | None, described: list[str] | None) -> Row:
    """A module: what its service says of it, against the skills its AAS says it has (None: no AAS)."""
    part = f"{name} module"
    if health is None:
        return part, TODO, "its service does not answer: switched on, on the network?"
    state = health.get("module") or {}
    wrong = list(health.get("problems") or [])
    if described is None:
        wrong.append("has no AAS on the server")
    elif state.get("skills") and (lacks := [s for s in described if s not in state["skills"]]):
        wrong.append(f"its program has no {', '.join(lacks)}, which its AAS describes: load today's program (pi.py module)")
    if not wrong:                                           # else these follow from it
        if state.get("state") != "Execute":
            wrong.append(f"is {state.get('state')}: Reset (homes it)")
        if away := [axis for axis, home in (state.get("homed") or {}).items() if not home]:
            wrong.append(f"not homed: {', '.join(away)}")
        if state.get("occupied"):
            wrong.append("still occupied")
        if failed := [s for s, how in (state.get("skills") or {}).items() if how not in ("Idle", "Complete")]:
            wrong.append(f"skills not idle: {', '.join(failed)}")
    return (part, TODO, "; ".join(wrong)) if wrong else (part, OK, "Execute, homed, free, its program as its AAS says")


def orders(found: list[tuple[str, str, bool]]) -> Row:
    """The orders: name, status, whether the product they name is on the server."""
    left = [f"{name} is {status}" + ("" if there else " and names a product that is not on the server (place it again)")
            for name, status, there in sorted(found) if status in OPEN]
    if left:
        return "Orders", TODO, "; ".join(left) + ". The agents take what is Released as soon as they run: cancel what is not to be made"
    return "Orders", OK, f"none open ({len(found)} on the server)"


def line(view: dict | None, modules: list[str], before_agents: bool) -> list[Row]:
    """What the gateway says while the agents run."""
    if view is None:
        return [("Agents", OK, "do not run yet")] if before_agents else \
            [("Agents", TODO, "the gateway does not answer: lab_server.py deploy --agents (it homes the modules)")]
    rows, state, mode = [], view.get("state"), view.get("mode")
    if before_agents:
        rows.append(("Agents", TODO, "run already"))
    good = state in RUNNING and mode == "Production"
    rows.append(("Line", OK if good else TODO, f"{state}, {mode}, by {view.get('orchestrator')}"
                 + ("" if good else ": Reset, or the mode Production, on the page Live")))
    machines = {m["agent"]: m for m in view.get("machines") or []}
    if missing := [m for m in modules if not any(a.lower().replace("-", "").removesuffix("module") == m.lower() for a in machines)]:
        rows.append(("Agents", TODO, f"none runs for {', '.join(missing)}"))
    low, away, waiting = [], [], []
    for agent, m in machines.items():
        if m.get("taken_out") or m.get("connected") is False:
            away.append(agent)
        if m.get("waits_for_reset"):
            waiting.append(agent)
        for what, stock in (m.get("stock") or {}).items():
            capacity, level = stock.get("capacity") or 0, stock.get("level") or 0
            if capacity and level != (0 if stock.get("collect") else capacity):
                low.append(f"{agent}: {'empty' if stock.get('collect') else 'refill'} {what} ({level} of {capacity})")
        if m.get("shuttles") is not None:
            for key, said in (("out", "out of service"), ("to_service", "on the way to service"), ("at_service", "at service")):
                if m.get(key):
                    away.append(f"shuttle {', '.join(map(str, m[key]))} {said}")
            if m.get("units"):
                rows.append(("Shuttles", TODO, "vials still on them: " + ", ".join(f"{u} on {s}" for u, s in m["units"].items())))
    if not machines:
        return rows
    for part, wrong, said in (("Taken out", away, "nothing"), ("Waits for a reset", waiting, "nobody"),
                              ("Stock", low, "full nests and magazines, the finished ones empty")):
        rows.append((part, TODO if wrong else OK, "; ".join(wrong) or said))
    return rows


def order_states(aas: str, shells: list[dict]) -> list[tuple[str, str, bool]]:
    found, there = [], {shell["id"] for shell in shells}
    for shell in shells:
        for ref in shell.get("submodels") or []:
            key = ref["keys"][-1]["value"]
            if key.endswith("/OrderInformation"):
                information = get(f"{aas}/submodels/{register.b64(key)}")
                product = ((child(information, "Product") or {}).get("value") or {}).get("keys") or [{}]
                found.append(((child(information, "Name") or {}).get("value") or shell["idShort"],
                              (child(information, "Status") or {}).get("value", "?"), product[0].get("value") in there))
    return found


def look(host: str, without: list[str], before_agents: bool) -> list[Row]:
    """Every part, asked at the same time."""
    aas = f"http://{host}:8081"
    with ThreadPoolExecutor(8) as pool:
        up, status = pool.submit(servers, host), pool.submit(get, f"http://{host}:8085/management/status")
        view, listed = pool.submit(get, f"http://{host}:8096/line", 5.0), pool.submit(get, f"{aas}/shells?limit=1000")
        services = pool.submit(register.services, [*register.candidates(None), host])
        shells = (listed.result() or {}).get("result", [])
        made = pool.submit(order_states, aas, shells)
        there = {s["module"]: s for s in services.result()}
        health = dict(zip(there, pool.map(lambda s: register.ask(s["host"], f"{s['path']}/health", 8.0), there.values())))
        # A module on the line has an AAS of the line's kind of module, or answers itself.
        skills = {}
        for shell in shells:
            key = next((r["keys"][-1]["value"] for r in shell.get("submodels") or [] if r["keys"][-1]["value"].endswith("/Skills")), None)
            if key and shell["idShort"].endswith("Module"):
                skills[shell["idShort"].removesuffix("Module")] = pool.submit(get, f"{aas}/submodels/{register.b64(key)}")
        skills = {name: built_skills(found.result()) for name, found in skills.items()}
        names = sorted({*skills, *there})
        rows = [*up.result(), dmp(status.result())]
        rows += [(f"{n} module", LEFT_OUT, "") if n in without else module(n, health.get(n), skills.get(n)) for n in names]
        rows.append(orders(made.result()) if shells else ("Orders", TODO, "the AAS server does not list its AASs"))
        return rows + line(view.result(), [n for n in names if n not in without], before_agents)


def show(rows: list[Row]) -> str:
    wide = max(len(part) for part, _, _ in rows)
    return "\n".join(f"{part:<{wide}}  {how:<8}  {said}".rstrip() for part, how, said in rows)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--host", default=SERVER, help=f"where the stack runs (default {SERVER})")
    parser.add_argument("--without", nargs="+", default=[], metavar="MODULE", help="modules this run does without")
    parser.add_argument("--before-agents", action="store_true", help="the agents are not started yet")
    parser.add_argument("--wait", action="store_true", help="look again every 5 s until all is well")
    args = parser.parse_args(argv)
    start, last = time.monotonic(), None
    while True:
        rows = look(args.host, args.without, args.before_agents)
        left = [r for r in rows if r[1] == TODO]
        if rows != last:
            print(show(rows) + f"\n{len(left)} to do" if left else show(rows) + "\nReady", flush=True)
            last = rows
        if not left or not args.wait:
            break
        time.sleep(5)
    if args.wait:
        print(f"after {(time.monotonic() - start) / 60:.1f} min")
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
