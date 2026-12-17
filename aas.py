"""The lab's AAS stack on this computer (aas/compose.yaml): BaSyx, the DMP, InfluxDB, the state store, the skill service.

    python aas.py up          # write the secrets to aas/.env if there are none, start it all
    python aas.py up --agents # ... with the line's agents (the multi-agent orchestrator)
    python aas.py up --orders # ... with the order manager (modorder; the web UI's Orders module), on bt-controller
    python aas.py up --stations          # ... with the simulated PackML stations (station-simulator, aas/stations.yaml)
    python aas.py up --stations --camera # ... and the inspection station, which needs a camera
    python aas.py status      # the containers, and what the DMP made of the AIMCs
    python aas.py status FillingModuleAAS    # ... and why each of its mappings that does not run does not
    python aas.py rows FillingModuleAAS      # the latest row of each of a module's time series
    python aas.py logs dmp
    python aas.py down        # stop it (InfluxDB keeps its data in a volume)

Web UI http://localhost:3000, AAS environment http://localhost:8081, DMP http://localhost:8085,
InfluxDB http://localhost:8086 (user admin; password and token in aas/.env, never committed; buckets ap2030, the DMP's
series, and execution, the controller's trace),
the state store http://localhost:7878 (SPARQL: /query, /update),
skill service http://localhost:8090 (the web UI's matching and planning), with --agents their orders
at http://localhost:8095/orders and XMPP on 5222, with --orders the order manager at http://localhost:8096.

The DMP builds its routes from the AIMCs in the AAS environment and follows its submodel events, so
an AAS published there (modreg serve --basyx http://localhost:8081, or cell/examples/example_line.py)
is running a moment later: its Operations call the module's methods, its properties fill the series.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_URL = "https://smartproductionlab.aau.dk"     # aas-model's: the ids of the lab's AASs start with it
STACK = Path(__file__).resolve().parent / "aas"
ENV = STACK / ".env"
DMP = "http://localhost:8085"
INFLUX = "http://localhost:8086"
BUCKET = "ap2030"
TRACE_BUCKET = "execution"      # the executors' trace (plan D48, 4.15): bt-controller's TRACE_INFLUX_BUCKET


STATIONS = STACK / "stations.yaml"


def compose(*args: str, stations: bool = False) -> None:
    files = ["-f", str(STACK / "compose.yaml"), *(["-f", str(STATIONS)] if stations else [])]
    subprocess.run(["docker", "compose", *files, *args], check=True)


def agents_secret() -> str:
    """The secret the agents' XMPP passwords are made from, as lineagents takes it on this computer
    (lineagents.manager.agents_secret: LINEAGENTS_SECRET, else ~/.lineagents-secret), so that agents
    run here and in the stack's container log in to the same accounts."""
    if os.environ.get("LINEAGENTS_SECRET"):
        return os.environ["LINEAGENTS_SECRET"]
    kept = Path.home() / ".lineagents-secret"
    if not kept.exists():
        kept.write_text(secrets.token_urlsafe(32), encoding="utf-8")
    return kept.read_text(encoding="utf-8").strip()


def keep(name: str, value: str) -> None:
    """Add ``name=value`` to the stack's .env unless it has the name already."""
    lines = ENV.read_text(encoding="utf-8").splitlines()
    if not any(line.startswith(f"{name}=") for line in lines):
        ENV.write_text("\n".join([*lines, f"{name}={value}"]) + "\n", encoding="utf-8")


def secret(name: str) -> str:
    for line in ENV.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key == name:
            return value
    sys.exit(f"{name} is not in {ENV}: run deploy/aas.py up")


def up(args) -> None:
    """Start the stack; the first time, make up InfluxDB's password and token."""
    if not ENV.exists():
        ENV.write_text(f"INFLUX_PASSWORD={secrets.token_urlsafe(18)}\nINFLUX_TOKEN={secrets.token_urlsafe(32)}\n",
                       encoding="utf-8")
        print(f"Wrote new secrets to {ENV}")
    keep("LINEAGENTS_SECRET", agents_secret())
    profiles = [*(["--profile", "agents"] if args.agents else []), *(["--profile", "camera"] if args.camera else []),
                *(["--profile", "orders"] if args.orders else [])]
    compose(*profiles, "up", "-d", "--build", stations=args.stations or args.camera)
    bucket(TRACE_BUCKET)


def influx(method: str, path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(f"{INFLUX}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Token {secret('INFLUX_TOKEN')}",
                                              "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as answer:
        return json.load(answer)


def bucket(name: str, wait: float = 60.0) -> None:
    """Create InfluxDB's bucket `name` in the org unless it exists (no retention yet: open question 11)."""
    deadline = time.monotonic() + wait
    while True:
        try:
            with urllib.request.urlopen(f"{INFLUX}/health", timeout=5):
                break
        except OSError:
            if time.monotonic() > deadline:
                print(f"InfluxDB does not answer at {INFLUX}: bucket {name} not checked")
                return
            time.sleep(2)
    try:
        if influx("GET", f"/api/v2/buckets?org=ap2030&name={name}").get("buckets"):
            return
    except urllib.error.HTTPError as e:
        if e.code != 404:   # InfluxDB answers a name it does not know with 404
            raise
    org = influx("GET", "/api/v2/orgs?org=ap2030")["orgs"][0]["id"]
    influx("POST", "/api/v2/buckets", {"orgID": org, "name": name, "retentionRules": []})
    print(f"Created InfluxDB bucket {name}")


def down(args) -> None:
    # The agents, the order manager and the stations too, if they run.
    compose("--profile", "agents", "--profile", "camera", "--profile", "orders", "down", "--remove-orphans", stations=True)


def logs(args) -> None:
    compose("logs", "--tail", str(args.lines), *([args.service] if args.service else []))


def dmp(path: str) -> dict:
    try:
        with urllib.request.urlopen(f"{DMP}{path}", timeout=5) as answer:
            return json.load(answer)
    except OSError as e:
        sys.exit(f"The DMP does not answer at {DMP}: {e}")


def status(args) -> None:
    """The containers, how many mappings the DMP runs (installed) and does not; with an AAS, why
    each of its mappings that does not run does not."""
    compose("ps")
    found = dmp("/management/status")
    states: dict[str, int] = {}
    for m in found.get("mappings") or []:
        key = m.get("state", "?") + (f" ({m['category']})" if m.get("category") else "")
        states[key] = states.get(key, 0) + 1
    print(f"DMP: converged {found.get('converged')}, mappings {dict(sorted(states.items()))}")
    if args.asset:
        aimc = args.asset if "://" in args.asset else f"{BASE_URL}/aas/{args.asset}/submodels/AssetInterfacesMappingConfiguration"
        mine = dmp(f"/management/mappings?aimc={urllib.parse.quote(aimc, safe='')}").get("mappings") or []
        print(f"{args.asset}: {len(mine)} mappings, {sum(m['state'] == 'installed' for m in mine)} installed")
        for m in mine:
            if m["state"] != "installed":
                print(f"  [{m['listIndex']}] {m['state']} {m['category']}")
                for d in m.get("diagnostics") or []:
                    print(f"      {d['path']}: {d['message']}")


def rows(args) -> None:
    """The latest value of every field of an asset's series, by measurement."""
    flux = (f'from(bucket: "{BUCKET}") |> range(start: -{args.since}) |> filter(fn: (r) => r["asset"] == "{args.asset}")'
            ' |> last() |> keep(columns: ["_time", "_measurement", "_field", "_value"])')
    request = urllib.request.Request(f"{INFLUX}/api/v2/query?org=ap2030", data=json.dumps({"query": flux}).encode(),
                                     headers={"Authorization": f"Token {secret('INFLUX_TOKEN')}",
                                              "Content-Type": "application/json", "Accept": "application/csv"})
    with urllib.request.urlopen(request, timeout=10) as answer:
        table = [row for row in csv.reader(answer.read().decode("utf-8").splitlines()) if row]
    header = next((row for row in table if "_field" in row), [])
    found = sorted((r[header.index("_measurement")], r[header.index("_field")], r[header.index("_time")], r[header.index("_value")])
                   for r in table if r is not header and r != header and len(r) == len(header))
    for measurement, field, time, value in found:
        print(f"{measurement:28} {field:48} {value:>12}  {time}")
    if not found:
        print(f"No rows of {args.asset} in the last {args.since}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name, fn in [("up", up), ("down", down), ("status", status), ("logs", logs), ("rows", rows)]:
        sub = commands.add_parser(name)
        sub.set_defaults(fn=fn)
        if name == "up":
            sub.add_argument("--agents", action="store_true", help="also start the line's agents (profile agents)")
            sub.add_argument("--orders", action="store_true",
                             help="also start the order manager (profile orders; bt-controller as slice/README.md says)")
            sub.add_argument("--stations", action="store_true",
                             help="also start the simulated PackML stations (station-simulator beside this repository)")
            sub.add_argument("--camera", action="store_true", help="also the inspection station, which needs a camera")
        if name == "status":
            sub.add_argument("asset", nargs="?", help="an AAS idShort (or its AIMC's id): why its mappings do not run")
        if name == "logs":
            sub.add_argument("service", nargs="?")
            sub.add_argument("--lines", type=int, default=100)
        if name == "rows":
            sub.add_argument("asset", help="the AAS idShort the series are tagged with, e.g. FillingModuleAAS")
            sub.add_argument("--since", default="1h", help="how far back, a Flux duration (default 1h)")
    args = parser.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
