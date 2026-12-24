"""A module's own service on its Raspberry Pi: what the module is, where it stands and how it is, over HTTP,
for the registration (deploy/register.py) and the dashboard (aaspire-internal plan-module-service.md).

    GET /            the module's name, the Pi's MAC (the switch knows it by) and these endpoints
    GET /aas         the module's AASX file: its AAS and its components', with their pictures and CAD (written by
                     pi.py module or pi.py aas); an ETag says which, and who has that one is answered 304
    GET /position    where it stands: its switch port, its place around the table, its pose relative to
                     the table's base (the table's AAS and coordinate); 404 until the registration set it
    PUT /position    ... as the registration found it; kept in /data across restarts
    GET /health      ok, degraded or down, the problems, and its parts: the containers, the 4diac
                     program, the module, the Pi

It announces itself by mDNS (DNS-SD): the service ``_aaspire-module._tcp`` named after the Pi, port 8000, TXT
``module`` and ``mac``, so the registration on the lab server finds it as soon as it is up (register.py; it scans
the subnet as well, for a module whose announcement does not reach it). ``ANNOUNCE=0`` turns it off.

It runs in a container beside FORTE's (its own compose project in ~/module-service, pi.py service), on the
host's network, port 8000, plain HTTP (the lab network is closed). The module is read over OPC UA from
FORTE on the same Pi, its overall state only: the module's State, whether it is occupied, each axis
homed, each skill's state; not its tags. The containers come from Docker's socket (read only), the
program from FORTE's boot file, the Pi from /proc and /sys.

Settings (environment): OPCUA (opc.tcp://127.0.0.1:4840), PACKAGES (/manifest, the folder with <Module>.aasx),
BOOT (/boot/forte.fboot), DATA (/data), DOCKER (/var/run/docker.sock), CAMERA (http://127.0.0.1:8001/health, asked
only where a container ``camera`` runs), ANNOUNCE (1).
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import time

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
import httpx
from pydantic import BaseModel

OPCUA = os.environ.get("OPCUA", "opc.tcp://127.0.0.1:4840")
PACKAGES = Path(os.environ.get("PACKAGES", "/manifest"))
AASX = "application/asset-administration-shell-package"
BOOT = Path(os.environ.get("BOOT", "/boot/forte.fboot"))
DATA = Path(os.environ.get("DATA", "/data"))
CAMERA = os.environ.get("CAMERA", "http://127.0.0.1:8001/health")       # an inspection module's camera service
DOCKER = os.environ.get("DOCKER", "/var/run/docker.sock")
ANNOUNCE = os.environ.get("ANNOUNCE", "1") != "0"
PORTS = {"opcua": 4840, "management": 61499}
SERVICE_TYPE = "_aaspire-module._tcp.local."

# The module's and the skills' states as the generated programs number them (aaspire-tools modgen/library.py).
STATES = {"Clearing": 1, "Stopped": 2, "Starting": 3, "Idle": 4, "Execute": 6, "Stopping": 7, "Aborting": 8,
          "Aborted": 9, "Resetting": 15}
SKILL_STATES = {"Idle": 0, "Running": 1, "Stopping": 2, "Succeeded": 3, "Failed": 4, "Aborted": 5}
# A module stopped, or on its way there, is as it should be when the line is not running: only an abort is trouble.
TROUBLED = {"Aborting", "Aborted"}
HOT_C, FULL = 80.0, 0.9            # degraded above: the SoC's temperature, the share of the disk used
CACHE_S = 1.0                      # /health answers from one look for this long

def address() -> str | None:
    """The Pi's address on the lab network: the one it would reach the network from (no packet is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("172.20.100.1", 9))
            return probe.getsockname()[0]
        except OSError:
            return None


def announcement():
    """The module's DNS-SD announcement (zeroconf's ServiceInfo): the service on port 8000, named after the Pi."""
    from zeroconf.asyncio import AsyncServiceInfo
    host = socket.gethostname().split(".")[0]
    at = address()
    if at is None:
        return None
    return AsyncServiceInfo(SERVICE_TYPE, f"{host}.{SERVICE_TYPE}", port=8000, server=f"{host}.local.",
                            parsed_addresses=[at],
                            properties={"module": module_name() or "", "mac": mac() or "", "path": "/"})


@asynccontextmanager
async def lifespan(app):
    announced = None
    if ANNOUNCE:
        try:                                   # the service works without it: register.py scans as well
            from zeroconf import IPVersion
            from zeroconf.asyncio import AsyncZeroconf
            info = announcement()
            if info is not None:
                announced = (AsyncZeroconf(ip_version=IPVersion.V4Only), info)
                await announced[0].async_register_service(info)
        except Exception as error:             # noqa: BLE001 (no zeroconf, no network yet: say so, go on)
            print(f"no mDNS announcement: {error}", flush=True)
            announced = None
    yield
    if announced is not None:
        await announced[0].async_unregister_service(announced[1])     # the goodbye: registration hears it
        await announced[0].async_close()
    await MODULE.close()


app = FastAPI(title="AASPIRE module service", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "PUT"], allow_headers=["*"])


class Pose(BaseModel):
    """Relative to the table's base, as the Configurator places a module: on the table's edge, x and y in mm,
    yaw in degrees (0 on the south edge, 90 east, 180 north, -90 west)."""
    x: float
    y: float
    yaw: float = 0.0


class Position(BaseModel):
    port: str | None = None                # the switch port it is plugged into
    side: str | None = None                # west, south, east or north of the table
    flyway: int | None = None              # along that side, from the table's base corner
    pose: Pose | None = None
    relative_to: list[str] = ["PlanarTable", "TableBase"]   # the AAS and its coordinate
    set_by: str | None = None
    at: str | None = None


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def package() -> Path | None:
    """The module's AASX file, named after the module (its object on the OPC UA server); None before pi.py wrote it."""
    return next(iter(sorted(PACKAGES.glob("*.aasx"))), None)


def module_name() -> str | None:
    found = package()
    return found.stem if found else None


def mac() -> str | None:
    """The Pi's wired MAC (the container shares the host's network), which the switch knows it by."""
    try:
        return Path("/sys/class/net/eth0/address").read_text().strip()
    except OSError:
        return None


@app.get("/")
def index():
    return {"module": module_name(), "mac": mac(), "endpoints": ["/aas", "/position", "/health"]}


@app.get("/aas")
def aas(request: Request):
    found = package()
    if found is None:
        raise HTTPException(404, f"no AASX file in {PACKAGES} (pi.py module, or pi.py aas, writes it)")
    stat = found.stat()
    headers = {"ETag": f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'}
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    return Response(found.read_bytes(), media_type=AASX,
                    headers={**headers, "Content-Disposition": f'attachment; filename="{found.name}"'})


@app.get("/position")
def get_position():
    try:
        return json.loads((DATA / "position.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(404, "not placed yet: the registration sets it from the switch port")


@app.put("/position")
def put_position(position: Position):
    position.at = position.at or now()
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = DATA / "position.json.tmp"
    tmp.write_text(position.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(DATA / "position.json")
    return position


# ---- health ------------------------------------------------------------------------------------------

async def containers() -> list[dict]:
    """Every container on the Pi: name, image, state, restarts, since when."""
    async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=DOCKER), base_url="http://docker",
                                 timeout=3) as docker:
        found = []
        for c in (await docker.get("/containers/json", params={"all": "true"})).json():
            info = (await docker.get(f"/containers/{c['Id']}/json")).json()
            found.append({"name": c["Names"][0].lstrip("/"), "image": c["Image"], "state": c["State"],
                          "status": c["Status"], "restarts": info.get("RestartCount"),
                          "started": info.get("State", {}).get("StartedAt")})
        return sorted(found, key=lambda c: c["name"])


def program() -> dict:
    """FORTE's boot file: the application it starts with, how big, when deployed, its digest."""
    try:
        text, stat = BOOT.read_bytes(), BOOT.stat()
    except OSError:
        return {"deployed": False}
    names = re.findall(rb'<FB Name="([^".]+)\.[^"]*"', text)
    return {"deployed": True, "application": names[0].decode() if names else None,
            "blocks": len(re.findall(rb'Action="CREATE"><FB ', text)), "bytes": stat.st_size,
            "modified": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "sha256": hashlib.sha256(text).hexdigest()[:12]}


async def listening(port: int) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 1)
        writer.close()
        return True
    except (OSError, asyncio.TimeoutError):
        return False


class Module:
    """One OPC UA session to FORTE, kept open and made again when it fails."""

    def __init__(self, url: str):
        self.url, self.client, self.name = url, None, None

    async def connect(self):
        from asyncua import Client
        client = Client(self.url, timeout=2)
        await asyncio.wait_for(client.connect(), 3)
        self.client = client
        self.name = module_name()
        if not self.name:                   # no AASX file: the first object below /Objects that has a Module
            # (FORTE also puts Aliases and Locations there, ahead of the module's own object)
            for child in await client.nodes.objects.get_children():
                names = {(await c.read_browse_name()).Name for c in await child.get_children()}
                if "Module" in names:
                    self.name = (await child.read_browse_name()).Name
                    break

    async def read(self) -> dict:
        if self.client is None:
            await self.connect()
        try:
            return await asyncio.wait_for(self._read(), 3)
        except Exception:
            await self.close()
            raise

    async def _read(self) -> dict:
        root = await self.client.nodes.objects.get_child([f"1:{self.name}"])
        named = {(await c.read_browse_name()).Name: c for c in await root.get_children()}
        state = await (await named["Module"].get_child(["1:State"])).read_value()
        found = {"name": self.name, "state": name_of(STATES, state)}
        if "Occupation" in named:
            found["occupied"] = await (await named["Occupation"].get_child(["1:Occupied"])).read_value()
        if "Equipment" in named:
            homed = {}
            for item in await named["Equipment"].get_children():
                try:
                    homed[(await item.read_browse_name()).Name] = await (await item.get_child(["1:Homed"])).read_value()
                except Exception:           # equipment without a position
                    pass
            found["homed"] = homed
        if "Skills" in named:
            skills = {}
            for skill in await named["Skills"].get_children():
                try:
                    value = await (await skill.get_child(["1:State"])).read_value()
                except Exception:
                    continue
                skills[(await skill.read_browse_name()).Name] = name_of(SKILL_STATES, value)
            found["skills"] = skills
        return found

    async def close(self):
        client, self.client = self.client, None
        if client is not None:
            try:
                await asyncio.wait_for(client.disconnect(), 2)
            except Exception:
                pass


def name_of(table: dict, value) -> str:
    return next((k for k, v in table.items() if v == value), str(value))


def pi() -> dict:
    """The Pi itself: model, SoC temperature, load, memory, the disk of /data, uptime."""
    found = {}
    try:
        found["model"] = Path("/proc/device-tree/model").read_text().strip("\x00\n")
    except OSError:
        pass
    try:
        found["temperature_c"] = int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000
    except (OSError, ValueError):
        pass
    try:
        found["load"] = [float(v) for v in Path("/proc/loadavg").read_text().split()[:3]]
        found["uptime_s"] = int(float(Path("/proc/uptime").read_text().split()[0]))
        info = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())}
        found["memory_used"] = round(1 - info["MemAvailable"] / info["MemTotal"], 3)
    except (OSError, ValueError, KeyError):
        pass
    try:
        disk = os.statvfs(DATA if DATA.exists() else "/")
        found["disk_used"] = round(1 - disk.f_bavail / disk.f_blocks, 3)
    except OSError:
        pass
    return found


def judge(found: dict) -> tuple[str, list[str]]:
    """ok, degraded or down, and why."""
    down, degraded = [], []
    forte = next((c for c in found.get("containers") or [] if c["name"] == "forte"), None)
    if found.get("containers") is None:
        degraded.append("Docker not readable")
    elif forte is None or forte["state"] != "running":
        down.append(f"FORTE's container {'missing' if forte is None else forte['state']}")
    for c in found.get("containers") or []:
        if c["name"] != "forte" and c["state"] != "running":
            degraded.append(f"container {c['name']} {c['state']}")
    if not found["ports"]["opcua"]:
        down.append("OPC UA (4840) not answering")
    module = found.get("module")
    if module is None:
        if found["ports"]["opcua"]:
            degraded.append("the module's state not readable over OPC UA")
    elif module["state"] in TROUBLED:
        degraded.append(f"module {module['state']}")
    degraded += found.get("camera") or []
    if not found["program"]["deployed"]:
        down.append("no program deployed")
    if found["pi"].get("temperature_c", 0) >= HOT_C:
        degraded.append(f"Pi at {found['pi']['temperature_c']:.0f} C")
    if found["pi"].get("disk_used", 0) >= FULL:
        degraded.append(f"disk {found['pi']['disk_used']:.0%} used")
    return ("down" if down else "degraded" if degraded else "ok"), down + degraded


MODULE = Module(OPCUA)
_last: tuple[float, dict] | None = None
_lock = asyncio.Lock()


async def camera() -> list[str]:
    """What is wrong with the module's cameras, as their service says."""
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            return [f"camera {p}" for p in (await client.get(CAMERA)).json()["problems"]]
    except Exception:
        return ["the camera service does not answer"]


async def look() -> dict:
    found: dict = {"at": now()}
    try:
        found["containers"] = await containers()
    except Exception:
        found["containers"] = None
    found["program"] = program()
    found["ports"] = {name: await listening(port) for name, port in PORTS.items()}
    try:
        found["module"] = await MODULE.read() if found["ports"]["opcua"] else None
    except Exception:
        found["module"] = None
    if any(c["name"] == "camera" and c["state"] == "running" for c in found["containers"] or []):
        found["camera"] = await camera()
    found["pi"] = pi()
    found["status"], found["problems"] = judge(found)
    return found


@app.get("/health")
async def health():
    global _last
    async with _lock:
        if _last is None or time.monotonic() - _last[0] > CACHE_S:
            _last = (time.monotonic(), await look())
        return _last[1]
