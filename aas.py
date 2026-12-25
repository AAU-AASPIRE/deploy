"""The lab's AAS stack on this computer (aas/compose.yaml): BaSyx, the DMP, InfluxDB, the image store, the state store, the skill service.

    python aas.py up          # write the secrets to aas/.env if there are none, start it all
    python aas.py up --agents # ... with the line's agents (the multi-agent orchestrator)
    python aas.py up --orders # ... with the order manager (modorder; the web UI's Orders module), on bt-controller, and the
                              # line's gateway, for the commands in the web UI's Live view
    python aas.py up --scheduler         # ... with the web UI's simulation under the lab's scheduler (needs the image bt-controller:main)
    python aas.py up --stations          # ... with the simulated PackML stations (station-simulator, aas/stations.yaml)
    python aas.py up --stations --camera # ... and the inspection station, which needs a camera
    python aas.py status      # the containers, and what the DMP made of the AIMCs
    python aas.py status FillingModule    # ... and why each of its mappings that does not run does not
    python aas.py rows FillingModule      # the latest row of each of a module's time series
    python aas.py logs dmp
    python aas.py down        # stop it (InfluxDB keeps its data in a volume)

Web UI http://localhost:3000, AAS environment http://localhost:8081, DMP http://localhost:8085,
InfluxDB http://localhost:8086 (user admin; password and token in aas/.env, never committed; buckets ap2030, the DMP's
series, and execution, the controller's trace),
the inspection images http://localhost:8333/inspection/... (S3; the cameras' key in aas/.env),
the state store http://localhost:7878 (SPARQL: /query, /update),
skill service http://localhost:8090 (the web UI's matching and planning), with --agents their orders
at http://localhost:8095/orders; the agents' Zenoh router on 7447 (lab-zenohd); with --agents or --orders the line's
gateway on 8096, with --orders the order manager at http://localhost:8098. The simulation service is on 8097, that of the lab's own
scheduler, with --scheduler, on 8099.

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
STATE_STORE = "http://localhost:7878"
BUCKET = "ap2030"
TRACE_BUCKET = "execution"      # the executors' trace (plan D48, 4.15): bt-controller's TRACE_INFLUX_BUCKET


STATIONS = STACK / "stations.yaml"


def compose(*args: str, stations: bool = False) -> None:
    files = ["-f", str(STACK / "compose.yaml"), *(["-f", str(STATIONS)] if stations else [])]
    subprocess.run(["docker", "compose", *files, *args], check=True)


def in_charge(agents: bool, orders: bool, lines: list[str]) -> str | None:
    """Who the line's gateway takes to be in charge where nothing is kept, if nobody said it (LINE_ORCHESTRATOR in the shell or
    in .env): the behaviour tree where its order manager is started and the agents are not."""
    said = "LINE_ORCHESTRATOR" in os.environ or any(line.startswith("LINE_ORCHESTRATOR=") for line in lines)
    return "bt" if orders and not agents and not said else None


def secret(name: str) -> str:
    for line in ENV.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key == name:
            return value
    sys.exit(f"{name} is not in {ENV}: run deploy/aas.py up")


def with_secrets(lines: list[str]) -> list[str]:
    """.env's lines with the secrets it does not have yet made up: InfluxDB's, and the key the cameras send their
    images to the image store with (since 23 Dec: added to a .env from before)."""
    have = {line.partition("=")[0] for line in lines}
    made = {"INFLUX_PASSWORD": lambda: secrets.token_urlsafe(18), "INFLUX_TOKEN": lambda: secrets.token_urlsafe(32),
            "IMAGE_STORE_KEY": lambda: "camera", "IMAGE_STORE_SECRET": lambda: secrets.token_urlsafe(32)}
    new = [f"{name}={make()}" for name, make in made.items() if name not in have]
    if new:
        print(f"Wrote new secrets to {ENV}: {', '.join(line.partition('=')[0] for line in new)}")
    return [*lines, *new]


def up(args) -> None:
    """Start the stack; the first time, make up its secrets."""
    lines = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    if (now := with_secrets(lines)) != lines:
        ENV.write_text("\n".join(now) + "\n", encoding="utf-8")
    profiles = [*(["--profile", "agents"] if args.agents else []), *(["--profile", "camera"] if args.camera else []),
                *(["--profile", "orders"] if args.orders else []),
                *(["--profile", "scheduler"] if args.scheduler else [])]
    if who := in_charge(args.agents, args.orders, now):
        os.environ["LINE_ORCHESTRATOR"] = who
    if args.scheduler or args.agents or args.orders:   # their images, and the gateway's, are the services' or built on them
        compose("build", "skill-service")
    compose(*profiles, "up", "-d", "--build", stations=args.stations or args.camera)
    bucket(TRACE_BUCKET)
    print(vocabulary(wait=30.0))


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


def vocabulary(wait: float = 0.0) -> str:
    """Whether the state store holds the lab's vocabulary, which a container of its own loads at each start and then
    ends: when that fails, the store runs on without it and nothing else says so."""
    query = f"ASK {{ GRAPH <{BASE_URL}/state/vocabulary> {{ ?s ?p ?o }} }}"
    request = urllib.request.Request(f"{STATE_STORE}/query?{urllib.parse.urlencode({'query': query})}",
                                     headers={"Accept": "application/sparql-results+json"})
    deadline = time.monotonic() + wait
    while True:
        try:
            with urllib.request.urlopen(request, timeout=5) as answer:
                if json.load(answer)["boolean"]:
                    return "State store: vocabulary loaded"
            why = "has NO VOCABULARY; why: python aas.py logs state-store-vocabulary"
        except OSError as e:
            why = f"does not answer at {STATE_STORE}: {e}"
        if time.monotonic() >= deadline:
            return f"State store: {why}"
        time.sleep(1)


def down(args) -> None:
    # The agents, the order manager and the stations too, if they run.
    compose("--profile", "agents", "--profile", "camera", "--profile", "orders", "--profile", "scheduler", "down", "--remove-orphans", stations=True)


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
    print(vocabulary())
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
            sub.add_argument("--scheduler", action="store_true",
                             help="also start the web UI's simulation under the lab's scheduler (profile scheduler; needs the image "
                                  "bt-controller:main: docker build -t bt-controller:main bt-controller)")
            sub.add_argument("--stations", action="store_true",
                             help="also start the simulated PackML stations (station-simulator beside this repository)")
            sub.add_argument("--camera", action="store_true", help="also the inspection station, which needs a camera")
        if name == "status":
            sub.add_argument("asset", nargs="?", help="an AAS idShort (or its AIMC's id): why its mappings do not run")
        if name == "logs":
            sub.add_argument("service", nargs="?")
            sub.add_argument("--lines", type=int, default=100)
        if name == "rows":
            sub.add_argument("asset", help="the AAS idShort the series are tagged with, e.g. FillingModule")
            sub.add_argument("--since", default="1h", help="how far back, a Flux duration (default 1h)")
    args = parser.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
