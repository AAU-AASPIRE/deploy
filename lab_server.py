"""Deploy or redeploy the lab's stack on the research server (matrix-research-svr, 172.20.100.172): pull the
repositories, build and start the containers, check that every part answers.

On the server, the first time:

    git clone https://github.com/AAU-AASPIRE/deploy ~/aaspire/deploy
    python3 ~/aaspire/deploy/lab_server.py deploy

Then, from a development PC over SSH, or on the server without the ssh:

    ssh matrix-research-svr-usr@172.20.100.172 python3 aaspire/deploy/lab_server.py deploy
    python3 lab_server.py deploy          # on the server: pull, build, start, check (the default)
    python3 lab_server.py deploy --agents # ... with the line's agents: they bring every module they find to
                                          # Execute at their start (a Reset homes its axis): only with the go
                                          # of whoever is at the line
    python3 lab_server.py pull            # only pull the repositories
    python3 lab_server.py check           # only check what runs
    python3 lab_server.py down            # stop the stack (the data stays in its volumes)
    python3 lab_server.py snapshot --name rehearsal   # what runs, kept: commits, images, data (stops the stack for it)
    python3 lab_server.py snapshots       # the snapshots there are
    python3 lab_server.py restore rehearsal --yes     # back to it, without internet: what the stack holds now is lost

The repositories are cloned side by side in ~/aaspire (the folder this one is in), as on a PC, each at the branch
the stack is built from (REPOS). They are the server's copies, never edited there: a pull resets each one to its
remote branch, so what runs is what is pushed. So deploy, pull and down run on the server only (SERVER; ``--here``
for another computer that is to run the stack), and a pull stops before it touches anything when a repository has
changes or commits that are not pushed. When this repository itself changed, the new lab_server.py goes on.

The stack is aas/compose.yaml (aas.py's, the same as on a PC) with aas/server.yaml on top (restart policies), the
agents' profile only with ``--agents`` (a deploy without it removes their containers), and PUBLIC_HOST in
aas/.env: the address the descriptors and the web UI give out, the server's own on the lab network, and MQTT_ADDRESS, the address the broker listens on (the lab address only: a
Mosquitto of the server's own holds 127.0.0.1:1883). aas/.env also holds InfluxDB's password and token, made up the first time (aas.py).

A snapshot (SNAPSHOTS/<name>) holds what has to come back together: each repository's commit, the image every container
runs, kept under a tag of its own so that no later build or clean-up takes it, aas/.env, and every volume's files. The
volumes are read while the stack stands still, so the databases and the files agree with each other; it is up again after
a minute or two. A restore puts all of it back and starts the stack as it was, building and fetching nothing. The Pis' SD
cards and lab-robots (its own compose project) are not in it. Neither starts the line's agents: a snapshot is not taken
while they run, a restore starts them only with ``--agents``.

The check waits (``--wait``, default 600 s) until every container runs and is healthy, then asks each part over
HTTP; it ends with a table and exits with 1 when something does not answer.

Python 3 standard library only: it runs on the server as it is.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

DEPLOY = Path(__file__).resolve().parent
ROOT = DEPLOY.parent                           # ~/aaspire: the repositories side by side
STACK = DEPLOY / "aas"
ORG = "https://github.com/AAU-AASPIRE"
SNAPSHOTS = Path.home() / "snapshots"
SERVER = "172.20.100.172"                      # the only computer it deploys on without --here

# Each repository the stack builds or reads, from where and at which branch.
REPOS = [
    ("deploy", f"{ORG}/deploy", "main"),
    ("state-store", f"{ORG}/state-store", "main"),                    # included by aas/compose.yaml
    ("ontologies", f"{ORG}/ontologies", "main"),                      # the state store's vocabulary, the services
    ("aas-camel-dmp", f"{ORG}/aas-camel-dmp", "main"),                # writes the AASs' state to the state store
    ("basyx-aas-web-ui", f"{ORG}/basyx-aas-web-ui", "main"),          # the Configurator is on main since 11 Dec
    ("iec61499-mgmt-py", f"{ORG}/iec61499-mgmt-py", "main"),          # the services' image (services.Dockerfile)
    ("aaspire-tools", f"{ORG}/aaspire-tools", "main"),
    ("aaspire-mas", f"{ORG}/aaspire-mas", "main"),
    ("planar-controller", f"{ORG}/planar-controller", "main"),        # its simulated table, in the services' image
    ("aseptic-line", f"{ORG}/aseptic-line", "main"),                  # the modules' specs
]

# What answers when the stack is up: name, URL (on the server), the statuses that count as answering.
CHECKS = [
    ("AAS environment", "http://localhost:8081/shells", {200}),
    ("AAS registry", "http://localhost:8082/shell-descriptors", {200}),
    ("Submodel registry", "http://localhost:8083/submodel-descriptors", {200}),
    ("AAS discovery", "http://localhost:8084/lookup/shells", {200}),
    ("DMP", "http://localhost:8085/health", {200}),
    ("InfluxDB", "http://localhost:8086/ping", {204}),
    ("Image store", "http://localhost:8333/healthz", {200}),
    ("State store", "http://localhost:7878/", {200}),
    ("Web UI", "http://localhost:3000/", {200}),
    ("Skill service", "http://localhost:8090/health", {200}),
    ("Simulation", "http://localhost:8097/simulate", {200}),
    ("Zenoh router", "tcp://localhost:7447", None),
    ("MQTT broker", "tcp://HOST:1883", None),          # on the lab address only (compose.yaml)
    ("MQTT over WebSockets", "tcp://HOST:9001", None),
    ("Zenoh for the browser", "tcp://localhost:10000", None),
    ("MongoDB", "tcp://localhost:27017", None),
]
ONE_SHOT = {"state-store-vocabulary"}          # runs once at each start and ends


def run(*command: str, cwd: Path | None = None, quiet: bool = False) -> subprocess.CompletedProcess:
    if not quiet:
        print("$", " ".join(command), flush=True)
    return subprocess.run(command, cwd=cwd, check=True, text=True,
                          capture_output=quiet)


def unsaved(path: Path) -> str:
    """What a reset would lose in a repository: its changed files, its commits on no remote branch; else ""."""
    changed = run("git", "status", "--porcelain", "--untracked-files=no", cwd=path, quiet=True).stdout.splitlines()
    ahead = int(run("git", "rev-list", "--count", "HEAD", "--not", "--remotes", cwd=path, quiet=True).stdout)
    return ", ".join([*([f"{len(changed)} changed files"] if changed else []),
                      *([f"{ahead} commits not pushed"] if ahead else [])])


def pull() -> bool:
    """Clone or reset every repository to its remote branch; True when this one (deploy) changed. Nothing is
    touched when one of them holds work that the reset would lose."""
    lost = {name: unsaved(ROOT / name) for name, _, _ in REPOS if (ROOT / name / ".git").exists()}
    if any(lost.values()):
        sys.exit("Not pulled, a reset would lose work: " + "; ".join(f"{n}: {what}" for n, what in lost.items() if what))
    changed = False
    for name, url, branch in REPOS:
        path = ROOT / name
        if not (path / ".git").exists():
            run("git", "clone", "--branch", branch, url, str(path))
            continue
        before = run("git", "rev-parse", "HEAD", cwd=path, quiet=True).stdout.strip()
        run("git", "remote", "set-url", "origin", url, cwd=path, quiet=True)
        run("git", "fetch", "--quiet", "origin", branch, cwd=path)
        run("git", "checkout", "--quiet", "-B", branch, f"origin/{branch}", cwd=path, quiet=True)
        run("git", "reset", "--quiet", "--hard", f"origin/{branch}", cwd=path, quiet=True)
        after = run("git", "rev-parse", "--short", "HEAD", cwd=path, quiet=True).stdout.strip()
        print(f"  {name:18} {branch:12} {after}{'' if before.startswith(after) else '  (updated)'}", flush=True)
        changed |= name == "deploy" and not before.startswith(after)
    return changed


def address() -> str:
    """The server's own address on the lab network (the one it reaches the switch from)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("172.20.100.1", 9))
        return s.getsockname()[0]


def environment(host: str) -> None:
    """aas/.env: the secrets (made up the first time, as aas.py does), PUBLIC_HOST and MQTT_ADDRESS."""
    sys.path.insert(0, str(DEPLOY))
    import aas
    env = aas.ENV
    lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    lines = [line for line in aas.with_secrets(lines) if not line.startswith(("PUBLIC_HOST=", "MQTT_ADDRESS="))]
    lines += [f"PUBLIC_HOST={host}", f"MQTT_ADDRESS={host}"]
    env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(env, 0o600)


AGENTS = ("Agents (orders)", "http://localhost:8095/orders", {200})


def compose(*args: str, quiet: bool = False, agents: bool = True) -> subprocess.CompletedProcess:
    profile = ["--profile", "agents"] if agents else []
    return run("docker", "compose", "-f", str(STACK / "compose.yaml"), "-f", str(STACK / "server.yaml"),
               *profile, *args, cwd=STACK, quiet=quiet)


def containers() -> list[dict]:
    out = compose("ps", "--all", "--format", "json", quiet=True).stdout.strip()
    if not out:
        return []
    if out.startswith("["):
        return json.loads(out)
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def unready(found: list[dict]) -> list[str]:
    """The containers not (yet) as they should be: running, healthy if they have a health check."""
    bad = []
    for c in found:
        service, state, health = c.get("Service"), c.get("State"), c.get("Health") or ""
        if service in ONE_SHOT:
            if state == "exited" and c.get("ExitCode", 0) != 0:
                bad.append(f"{service} exited {c.get('ExitCode')}")
            continue
        if state != "running" or health not in ("", "healthy"):
            bad.append(f"{service} {state}{' ' + health if health else ''}")
    return bad


def answers(url: str, ok: set[int] | None) -> tuple[bool, str]:
    if url.startswith("tcp://"):
        host, port = url[6:].split(":")
        try:
            with socket.create_connection((host, int(port)), timeout=3):
                return True, "open"
        except OSError as e:
            return False, str(e)
    try:
        with urllib.request.urlopen(url, timeout=5) as answer:
            return answer.status in ok, str(answer.status)
    except urllib.error.HTTPError as e:
        return e.code in ok, str(e.code)
    except OSError as e:
        return False, str(getattr(e, "reason", e))


def check(wait: float, host: str) -> bool:
    """Wait until the containers are up and healthy, then ask every part; print the table."""
    checks = CHECKS + ([AGENTS] if any(c.get("Service") == "agents" and c.get("State") == "running"
                                       for c in containers()) else [])
    deadline = time.monotonic() + wait
    while True:
        found = containers()
        bad = unready(found) if found else ["no containers"]
        if not bad or time.monotonic() > deadline:
            break
        print(f"  waiting for: {', '.join(bad)}", flush=True)
        time.sleep(10)
    # A part may still be starting when its container runs (the web UI has no health check): asked again for a minute.
    for attempt in range(7):
        results = [(name, *answers(url.replace("HOST", host), ok), url.replace("localhost", host).replace("HOST", host))
                   for name, url, ok in checks]
        if all(r[1] for r in results) or attempt == 6:
            break
        print(f"  not answering yet: {', '.join(r[0] for r in results if not r[1])}", flush=True)
        time.sleep(10)
    width = max(len(r[0]) for r in results)
    print(f"\n{'Containers':{width}}  {'ok' if not bad else 'NOT ok: ' + ', '.join(bad)} ({len(found)})")
    for name, good, said, url in results:
        print(f"{name:{width}}  {'ok' if good else 'FAILED'}  {said:>6}  {url}")
    healthy = not bad and all(r[1] for r in results)
    print(f"\n{'Everything answers.' if healthy else 'Something does not answer: see above, and docker compose logs.'}")
    return healthy


# Snapshots -----------------------------------------------------------------------------------------------------------

def running() -> list[dict]:
    """The stack's containers as Docker has them (``docker inspect``), stopped ones too."""
    ids = [c["ID"] for c in containers()]
    return json.loads(run("docker", "inspect", *ids, quiet=True).stdout) if ids else []


def service(container: dict) -> str:
    return container["Config"]["Labels"]["com.docker.compose.service"]


def volumes(found: list[dict]) -> dict[str, dict]:
    """Each volume once, by where the first service has it (``mongo:/data/db``): one without a name gets another at the
    next start, its place stays."""
    kept, seen = {}, set()
    for c in sorted(found, key=service):
        for mount in sorted(c.get("Mounts") or [], key=lambda m: m["Destination"]):
            if mount["Type"] == "volume" and mount["Name"] not in seen:
                seen.add(mount["Name"])
                kept[f"{service(c)}:{mount['Destination']}"] = mount["Name"]
    return {where: {"volume": name, "file": re.sub(r"[^A-Za-z0-9.-]+", "_", where) + ".tar.gz"} for where, name in kept.items()}


def tar(folder: Path, volume: str, *command: str, read_only: bool) -> None:
    """``command`` in a container that has the volume and the snapshot's folder: root's files are read as they are."""
    run("docker", "run", "--rm", "--network", "none", "-v", f"{volume}:/volume{':ro' if read_only else ''}",
        "-v", f"{folder}:/snapshot{'' if read_only else ':ro'}", "--entrypoint", command[0], HELPER, *command[1:], quiet=True)


HELPER = "mongo:7.0"                           # an image the stack has anyway, with a shell and tar


def snapshot(name: str) -> int:
    folder = SNAPSHOTS / name
    if folder.exists():
        sys.exit(f"There is a snapshot {name} already ({folder}): give this one another name.")
    found = running()
    if not found:
        sys.exit("Nothing runs here: there is nothing to keep.")
    if any(service(c) == "agents" and c["State"]["Running"] for c in found):
        sys.exit("The line's agents run, and starting them again would reset and home every module: stop them first "
                 "(docker stop lab-agents), and start them again with the go of whoever is at the line.")
    lost = {n: unsaved(ROOT / n) for n, _, _ in REPOS if (ROOT / n / ".git").exists()}
    if any(lost.values()):
        sys.exit("Not kept, a commit alone would not bring it back: " + "; ".join(f"{n}: {w}" for n, w in lost.items() if w))
    partial = SNAPSHOTS / f".{name}.partial"       # its name only once it is whole
    partial.mkdir(parents=True, mode=0o700)
    kept = {"made": time.strftime("%Y-%m-%d %H:%M:%S"),
            "commits": {n: run("git", "rev-parse", "HEAD", cwd=ROOT / n, quiet=True).stdout.strip()
                        for n, _, _ in REPOS if (ROOT / n / ".git").exists()},
            "images": {c["Config"]["Image"]: c["Image"] for c in found},
            "services": sorted(service(c) for c in found),
            "volumes": volumes(found)}
    for image, digest in kept["images"].items():
        run("docker", "tag", digest, kept_tag(image, name), quiet=True)
    env = STACK / ".env"
    if env.exists():
        (partial / "env").write_bytes(env.read_bytes())
        os.chmod(partial / "env", 0o600)
    up = [c["Id"] for c in found if c["State"]["Running"]]
    print("the stack stands still while its volumes are read", flush=True)
    try:
        run("docker", "stop", *up, quiet=True)
        for where, v in kept["volumes"].items():
            tar(partial, v["volume"], "tar", "-C", "/volume", "-czf", f"/snapshot/{v['file']}", ".", read_only=True)
            print(f"  {where:44} {(partial / v['file']).stat().st_size / 1e6:9.1f} MB", flush=True)
    finally:
        run("docker", "start", *up, quiet=True)
    (partial / "snapshot.json").write_text(json.dumps(kept, indent=2) + "\n", encoding="utf-8")
    partial.rename(folder)
    print(f"kept as {name}: {folder}")
    return 0


def kept_tag(image: str, name: str) -> str:
    """The tag that keeps a snapshot's image: ``lab-services:1.0`` in rehearsal is ``lab-services:snapshot-rehearsal-1.0``."""
    repository, _, tag = image.rpartition(":") if ":" in image.rsplit("/", 1)[-1] else (image, "", "latest")
    return f"{repository}:snapshot-{name}-{tag}"


def snapshots() -> int:
    for folder in sorted(SNAPSHOTS.glob("*/snapshot.json")) if SNAPSHOTS.exists() else []:
        kept = json.loads(folder.read_text(encoding="utf-8"))
        size = sum(f.stat().st_size for f in folder.parent.iterdir()) / 1e6
        print(f"{folder.parent.name:24} {kept['made']}  {size:8.0f} MB  deploy {kept['commits'].get('deploy', '')[:7]}, "
              f"{len(kept['images'])} images, {len(kept['volumes'])} volumes")
    return 0


def restore(name: str, yes: bool, agents: bool = False) -> int:
    """Everything of a snapshot back in its place. What is missing is said before anything is touched. The line's agents
    come back only with ``agents``, as in a deploy: their start homes the axes."""
    folder = SNAPSHOTS / name
    if not (folder / "snapshot.json").exists():
        sys.exit(f"There is no snapshot {name} in {SNAPSHOTS} (lab_server.py snapshots lists them).")
    kept = json.loads((folder / "snapshot.json").read_text(encoding="utf-8"))
    missing = [v["file"] for v in kept["volumes"].values() if not (folder / v["file"]).exists()]
    for image in kept["images"]:
        if subprocess.run(["docker", "image", "inspect", kept_tag(image, name)], capture_output=True).returncode:
            missing.append(f"image {kept_tag(image, name)}")
    lost = {}
    for n, commit in kept["commits"].items():
        if (ROOT / n / ".git").exists():
            if what := unsaved(ROOT / n):
                lost[n] = what
            if subprocess.run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=ROOT / n, capture_output=True).returncode:
                missing.append(f"commit {commit[:7]} of {n}")
        else:
            missing.append(f"the repository {n}")
    if missing:
        sys.exit(f"Not restored, the snapshot is not whole: {', '.join(missing)}")
    if lost:
        sys.exit("Not restored, a repository has work that would be lost: " + "; ".join(f"{n}: {w}" for n, w in lost.items()))
    if not yes:
        sys.exit(f"This replaces everything the stack holds now (AASs, orders, journal, images) by what it held on {kept['made']}. "
                 "To keep what is there now, take a snapshot first. Then give --yes.")
    compose("down", "--remove-orphans")
    for n, commit in kept["commits"].items():
        run("git", "checkout", "--quiet", "--detach", commit, cwd=ROOT / n, quiet=True)
    for image in kept["images"]:
        run("docker", "tag", kept_tag(image, name), image, quiet=True)
    if (folder / "env").exists():
        (STACK / ".env").write_bytes((folder / "env").read_bytes())
        os.chmod(STACK / ".env", 0o600)
    # Made but not started: the volumes have to be there, and nobody may write to them yet.
    compose("up", "--no-start", "--no-build", "--pull", "never", agents=agents)
    now = volumes(running())
    if gone := sorted(set(kept["volumes"]) - set(now)):
        sys.exit(f"The stack has no volume at {', '.join(gone)}: nothing was written, and nothing runs.")
    for where, v in kept["volumes"].items():
        tar(folder, now[where]["volume"], "sh", "-c", f"find /volume -mindepth 1 -delete && tar -C /volume -xzf /snapshot/{v['file']}",
            read_only=False)
        print(f"  {where}", flush=True)
    compose("up", "-d", "--no-build", "--pull", "never", agents=agents)
    print(f"back to {name} ({kept['made']}); the repositories stand at its commits until the next pull or deploy")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", nargs="?", default="deploy", choices=["deploy", "pull", "check", "down", "snapshot", "snapshots", "restore"])
    parser.add_argument("snapshot", nargs="?", help="restore: which one")
    parser.add_argument("--name", default=time.strftime("%Y%m%d-%H%M%S"), help="snapshot: its name (default: the time)")
    parser.add_argument("--yes", action="store_true", help="restore: replace what the stack holds now")
    parser.add_argument("--host", help="the address the stack gives out (default: the server's on the lab network)")
    parser.add_argument("--wait", type=float, default=600, help="seconds to wait for the containers to be healthy")
    parser.add_argument("--no-pull", action="store_true", help="deploy what is checked out")
    parser.add_argument("--agents", action="store_true",
                        help="also the line's agents (they bring the modules they find to Execute: a Reset homes)")
    parser.add_argument("--here", action="store_true", help=f"deploy on this computer though it is not {SERVER}")
    args = parser.parse_args(argv)
    if args.command == "restore" and not args.snapshot:
        parser.error("restore which one? (lab_server.py snapshots lists them)")
    for name in (args.name, args.snapshot):
        if name and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,60}", name):
            parser.error(f"{name!r}: a snapshot's name has letters, digits, - and _ only")
    if args.command == "snapshots":
        return snapshots()
    here = address()
    if args.command != "check" and here != SERVER and not args.here:
        sys.exit(f"This computer is {here}, not the lab server ({SERVER}): run it there over SSH, or give --here. "
                 "It resets the repositories beside this one to what is pushed.")
    host = args.host or here
    if args.command == "down":
        compose("down", "--remove-orphans")
        return 0
    if args.command == "snapshot":
        return snapshot(args.name) or (0 if check(args.wait, host) else 1)
    if args.command == "restore":
        return restore(args.snapshot, args.yes, args.agents) or (0 if check(args.wait, host) else 1)
    if args.command in ("deploy", "pull") and not args.no_pull:
        if pull() and args.command == "deploy":
            # It pulls again: the new one may take a repository from another place or branch, or one more.
            print("deploy changed: going on with its new lab_server.py", flush=True)
            os.execv(sys.executable, [sys.executable, str(DEPLOY / "lab_server.py"), "deploy",
                                      "--host", host, "--wait", str(args.wait), *(["--agents"] if args.agents else []),
                                      *(["--here"] if args.here else [])])
        if args.command == "pull":
            return 0
    if args.command == "deploy":
        environment(host)
        if not args.agents:                     # not left running from an earlier deploy with --agents
            compose("rm", "--stop", "--force", "agents", "gateway")
        if args.agents:                         # their image is built on the services'
            compose("build", "skill-service")
        compose("up", "-d", "--build", "--remove-orphans", agents=args.agents)
    return 0 if check(args.wait, host) else 1


if __name__ == "__main__":
    sys.exit(main())
