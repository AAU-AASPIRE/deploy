"""The lab switch's host table: which port each MAC address is on, and so which port each module is on.

    python switch.py hosts                # every MAC the switch has learned, with its port and VLAN
    python switch.py modules              # each module of cell/modules: its Pi, its MAC, its port
    python switch.py modules --json       # the same as JSON, for a program

The switch is the lab's MikroTik CSS326-24G-2S+ on SwOS (172.20.100.1, ``--switch``). SwOS has no REST API
and sends no LLDP, but its web interface reads its tables as small files over HTTP with digest
authentication, and this reads the same ones:

- ``/link.b``: the ports, their names in ``nm`` (hex-encoded UTF-8, ``Port1`` ... ``SFP2``);
- ``/!dhost.b``: the dynamic host table, a list of ``{adr: MAC, prt: port index from 0, vid: VLAN}``.

Each is a JavaScript object literal (the web interface evaluates it): keys unquoted, strings in single
quotes and hex-encoded, numbers as ``0x..``. The login is ``--user`` (``SWOS_USER``, default ``admin``)
and ``SWOS_PASSWORD``, default none: the lab's switch has no password (10 Dec). ``--ask`` asks for it.

``modules`` reads each module Pi's MAC from the Pi itself (``/sys/class/net/eth0/address`` over SSH, as
pi.py logs in: the ``pi`` target's host and user in the spec) and finds it in the host table. A MAC the
switch has not seen lately (an idle port ages out after about five minutes) has no port.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import subprocess
import sys

import requests
from requests.auth import HTTPDigestAuth

from modgen import SPECS, load

SWITCH = "172.20.100.1"


def literal(text: str):
    """A SwOS answer as Python: its object literal made JSON (keys quoted, ' to ", 0x.. to numbers)."""
    text = re.sub(r"'([^']*)'", r'"\1"', text)
    text = re.sub(r"([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:", r'\1"\2":', text)
    text = re.sub(r"\b0x([0-9a-fA-F]+)\b", lambda m: str(int(m.group(1), 16)), text)
    return json.loads(text)


def decoded(hexed: str) -> str:
    """A SwOS string: hex-encoded UTF-8, ending at the first zero byte."""
    return bytes.fromhex(hexed).split(b"\0", 1)[0].decode("utf-8", errors="replace")


def mac(hexed: str) -> str:
    """``2ccf67aee9e0`` as ``2c:cf:67:ae:e9:e0``."""
    hexed = hexed.lower().replace(":", "")
    return ":".join(hexed[i:i + 2] for i in range(0, 12, 2))


class Switch:
    def __init__(self, host: str, user: str, password: str, timeout: float = 5):
        self.base, self.auth, self.timeout = f"http://{host}", HTTPDigestAuth(user, password), timeout

    def read(self, path: str):
        answer = requests.get(self.base + path, auth=self.auth, timeout=self.timeout)
        if answer.status_code == 401:
            raise SystemExit(f"{self.base}: the switch refused the login")
        answer.raise_for_status()
        return literal(answer.text)

    def ports(self) -> list[str]:
        """The ports' names, by index."""
        return [decoded(n) for n in self.read("/link.b").get("nm", [])]

    def hosts(self) -> list[dict]:
        """The learned MACs: ``{"mac", "port", "index", "vlan"}``, by port."""
        names = self.ports()
        hosts = [{"mac": mac(h["adr"]), "index": h["prt"],
                  "port": names[h["prt"]] if h["prt"] < len(names) else f"Port{h['prt'] + 1}",
                  "vlan": h.get("vid")} for h in self.read("/!dhost.b")]
        return sorted(hosts, key=lambda h: (h["index"], h["mac"]))


def pi_mac(user: str, host: str) -> str | None:
    """The Pi's Ethernet MAC, read on the Pi (SSH with a key, no prompt)."""
    run = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", f"{user}@{host}",
                          "cat /sys/class/net/eth0/address"], capture_output=True, text=True)
    return mac(run.stdout.strip()) if run.returncode == 0 and run.stdout.strip() else None


def on_pis() -> list[tuple]:
    """(path, spec) of the modules with a Pi of their own, run by FORTE or in Python; not the robots', which run on the
    lab's server (their target ``lab``)."""
    found = [(path, load(path)) for path in sorted([*SPECS.glob("*.yaml"), *(SPECS / "python").glob("*.yaml")])]
    return [(path, spec) for path, spec in found if "pi" in spec.targets and "lab" not in spec.targets]


def modules(switch: Switch) -> list[dict]:
    """Each module spec with a Pi: its name, address, MAC and switch port."""
    where = {h["mac"]: h for h in switch.hosts()}
    found = []
    for path, spec in on_pis():
        pi = spec.targets["pi"]
        address = pi_mac(pi.user, pi.host)
        host = where.get(address) if address else None
        found.append({"module": path.stem, "host": pi.host, "mac": address,
                      "port": host["port"] if host else None, "index": host["index"] if host else None})
    return found


def table(rows: list[dict], keys: list[str]) -> str:
    width = {k: max(len(k), *(len(str(r.get(k) or "-")) for r in rows)) for k in keys} if rows else {}
    lines = ["  ".join(k.ljust(width[k]) for k in keys)] if rows else []
    lines += ["  ".join(str(r.get(k) or "-").ljust(width[k]) for k in keys) for r in rows]
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["hosts", "modules"])
    parser.add_argument("--switch", default=os.environ.get("SWOS_HOST", SWITCH))
    parser.add_argument("--user", default=os.environ.get("SWOS_USER", "admin"))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--ask", action="store_true", help="ask for the password")
    args = parser.parse_args(argv)
    password = os.environ.get("SWOS_PASSWORD", "")
    if args.ask:
        password = getpass.getpass(f"SwOS password for {args.user}@{args.switch}: ")
    switch = Switch(args.switch, args.user, password)
    rows = switch.hosts() if args.command == "hosts" else modules(switch)
    keys = ["port", "mac", "vlan"] if args.command == "hosts" else ["module", "host", "mac", "port"]
    print(json.dumps(rows, indent=2) if args.json else table(rows, keys))


if __name__ == "__main__":
    sys.exit(main())
