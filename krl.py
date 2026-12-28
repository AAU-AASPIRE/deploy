"""The robots' KRL programs and their state over the C3 Bridge: what a robot runs and whether its module can
use it, our programs on it, a program put on it and read back. No motion: it reads, and writes only new
program files.

    python krl.py state KUKA1                 # mode, program and its state, path, drives, the job contract
    python krl.py list KUKA1                  # the Aaspire programs in KRC:\\R1\\Program
    python krl.py put KUKA1 AaspireTrial      # its .src and .dat from aseptic-line cell/robots/kuka, read back
    python krl.py put KUKA4 AaspireVars --from ../aaspire-internal/cad/cell/robots/KUKA4      # with that robot's own values
    python krl.py get KUKA1 AaspireInfeed --out backup/   # read a program's files back from the robot

KUKA1, KUKA4 and KUKA5 (or their modules' names: Loading, Unloading, Rejecting) are found in the robot
modules' specs (cell/modules/python, the Robot's ``device``). The workflow around these commands, from a
program put on a robot to its module run from our side in AUT, is aaspire-internal docs/robot-workflow.md.

``put`` writes only files the robot does not have. Over the C3 Bridge the controller neither overwrote a
file (16 Dec 2026, even with the program deselected) nor deleted one: a new version of a program is put
after its old files are deleted on the smartPAD (Navigator, the program deselected). A write that fails can
leave an empty file behind (it did in AUT): ``put`` reads every file back and says whether it is the same.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import socket
import struct
import sys

from modgen import SPECS, load

ROOT = Path(__file__).resolve().parents[1]
KRL = ROOT / "aseptic-line" / "cell" / "robots" / "kuka"
PROGRAM = "KRC:\\R1\\Program\\"
ROBOTS = {"KUKA1": "loading", "KUKA4": "unloading", "KUKA5": "rejecting"}

# C3 Bridge message types (ProxyFeatures of KUKA1's bridge, 1.6): 21 a directory's names, 29 a file's
# content written, 30 a file's content read.
LIST, WRITE_FILE, READ_FILE = 21, 29, 30


def address(robot: str) -> tuple[str, int]:
    """A robot's C3 Bridge, from its module's spec: by the robot's name or the module's."""
    name = ROBOTS.get(robot.upper(), robot.lower())
    path = SPECS / "python" / f"{name}.yaml"
    if not path.exists():
        sys.exit(f"no robot {robot}: one of {', '.join(ROBOTS)} or their modules")
    bridge = load(path).equipment["Robot"].device["c3bridge"]
    return bridge["host"], int(bridge["port"])


class Bridge:
    """One connection, its messages answered in turn."""

    def __init__(self, host: str, port: int, timeout: float = 10.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        self.tag = 0

    def close(self) -> None:
        self.sock.close()

    def call(self, kind: int, payload: bytes = b"") -> tuple[bytes, int, int]:
        """The answer's data, its error code and whether it was done (1)."""
        self.tag = (self.tag + 1) & 0xFFFF
        self.sock.sendall(struct.pack(">HHB", self.tag, len(payload) + 1, kind) + payload)
        _tag, length = struct.unpack(">HH", self._recv(4))
        body = self._recv(length)[1:]
        if len(body) < 3:
            return body, 0, 0
        err, ok = struct.unpack(">HB", body[-3:])
        return body[:-3], err, ok

    def _recv(self, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("the C3 Bridge closed the connection")
            data += chunk
        return data

    def read(self, name: str) -> str:
        """A variable's value as KRL writes it, or '?' if the controller refused."""
        raw = name.encode("latin-1")
        data, _err, ok = self.call(0, struct.pack(">H", len(raw)) + raw)
        if ok != 1 or len(data) < 2:
            return "?"
        return data[2:2 + struct.unpack(">H", data[:2])[0]].decode("latin-1").strip('"')

    def names(self, path: str = PROGRAM) -> list[str]:
        data, err, ok = self.call(LIST, struct.pack(">ii", 0, 0) + wide(path))
        if err != 1:
            raise RuntimeError(f"cannot list {path} (error {err})")
        count, i, out = struct.unpack(">H", data[:2])[0], 2, []
        for _ in range(count):
            n = struct.unpack(">H", data[i:i + 2])[0]
            out.append(data[i + 2:i + 2 + 2 * n].decode("utf-16-le"))
            i += 2 + 2 * n
        return out

    def read_file(self, path: str) -> bytes | None:
        """A file's content, or None if it cannot be read (missing, or empty after a failed write)."""
        raw = path.encode("utf-16-le")
        data, err, _ok = self.call(READ_FILE, struct.pack(">Bi", 1, 0) + struct.pack(">H", len(path)) + raw)
        if err != 1:
            self.call(READ_FILE, struct.pack(">B", 4))
            return None
        size, out = struct.unpack(">I", data[1:5])[0], b""
        while len(out) < size:
            data, err, _ok = self.call(READ_FILE, struct.pack(">BII", 2, len(out), 0xFFFFFFFF))
            n = struct.unpack(">I", data[5:9])[0] if err == 1 else 0
            if n == 0:
                break
            out += data[9:9 + n]
        self.call(READ_FILE, struct.pack(">B", 4))
        return out

    def write_file(self, path: str, content: bytes) -> str:
        """Write a new file (never over one: flags 0); '' if done, else why not."""
        data, err, _ok = self.call(WRITE_FILE, struct.pack(">BI", 1, len(content)))
        if err != 1:
            return f"refused at the start (error {err})"
        for off in range(0, len(content), 4096):
            chunk = content[off:off + 4096]
            data, err, _ok = self.call(WRITE_FILE, struct.pack(">BII", 2, off, len(chunk)) + chunk)
            if err != 1:
                return f"refused at byte {off} (error {err})"
        data, err, _ok = self.call(WRITE_FILE, struct.pack(">Bi", 4, 0) + wide(path))
        return "" if err == 1 else f"refused at the end (error {err})"


def wide(text: str) -> bytes:
    return struct.pack(">H", len(text)) + text.encode("utf-16-le")


def crlf(content: bytes) -> bytes:
    return content.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


def same(a: bytes | None, b: bytes) -> bool:
    return a is not None and a.replace(b"\r\n", b"\n").rstrip() == b.replace(b"\r\n", b"\n").rstrip()


STATE = ["$MODE_OP", "$PRO_NAME1[]", "$PRO_STATE1", "$PRO_IP1.SNR", "$ON_PATH", "$PERI_RDY", "$STOPMESS",
         "$OV_PRO", "AAS_READY", "AAS_BUSY", "AAS_JOB", "AAS_START", "AAS_ERROR_CODE"]


def advice(v: dict) -> str:
    """What the robot needs before its module can run it, from its state."""
    if v["AAS_READY"] == "?":
        return "no AaspireVars on this robot: put AaspireVars.dat first"
    if not v["$PRO_NAME1[]"]:
        return "no program selected: at the robot, T1, select it, then the BCO run (robot-workflow.md, 2)"
    if v["$ON_PATH"] != "TRUE":
        return "not on its path: at the robot, T1, hold Start until BCO reached, then until it waits (2)"
    if v["$MODE_OP"] != "#AUT":
        return f"in {v['$MODE_OP'][1:]}: switch to AUT, Ackn. all, drives I, the green Start key once (2)"
    if v["$PERI_RDY"] != "TRUE" or v["$STOPMESS"] == "TRUE":
        return "drives off or a stop message: Ackn. all, drives I, then the green Start key once"
    if v["$PRO_STATE1"] != "#P_ACTIVE":
        return f"program {v['$PRO_STATE1'][1:]}: the green Start key once (no job is picked up until then)"
    if v["AAS_BUSY"] == "TRUE":
        return f"running job {v['AAS_JOB']}"
    if v["AAS_READY"] == "TRUE":
        return "waiting for a job: its module can run it from our side (robotbench.py, the agents)"
    return "running, not waiting for a job yet"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["state", "list", "put", "get"])
    parser.add_argument("robot", help="KUKA1, KUKA4, KUKA5 or their modules' names")
    parser.add_argument("program", nargs="?", help="put, get: the program's name (its .src and .dat)")
    parser.add_argument("--out", type=Path, default=Path("."), help="get: where to write the files")
    parser.add_argument("--from", dest="folder", type=Path, default=KRL, help="put: the folder with the files (default: the programs without values)")
    args = parser.parse_args(argv)
    if args.command in ("put", "get") and not args.program:
        parser.error(f"{args.command}: which program")

    host, port = address(args.robot)
    bridge = Bridge(host, port)
    try:
        if args.command == "state":
            values = {name: bridge.read(name) for name in STATE}
            print(f"{args.robot} ({host}:{port})")
            for name, value in values.items():
                print(f"  {name:16} {value}")
            print("->", advice(values))
            return 0

        if args.command == "list":
            for name in bridge.names():
                if name.lower().startswith("aaspire"):
                    print(name)
            return 0

        if args.command == "get":
            args.out.mkdir(parents=True, exist_ok=True)
            found = 0
            for suffix in (".src", ".dat"):
                content = bridge.read_file(PROGRAM + args.program + suffix)
                if content is None:
                    print(f"{args.program}{suffix}: not on {args.robot} (or empty)")
                    continue
                (args.out / f"{args.program}{suffix}").write_bytes(content)
                print(f"{args.program}{suffix}: {len(content)} bytes -> {args.out / (args.program + suffix)}")
                found += 1
            return 0 if found else 1

        files = [p for p in (args.folder / f"{args.program}.src", args.folder / f"{args.program}.dat") if p.exists()]
        if not files:
            sys.exit(f"no {args.program}.src or .dat in {args.folder}")
        there = {n.lower() for n in bridge.names()}
        clash = [p.name for p in files if p.name.lower() in there or p.stem.lower() in there]
        if clash:
            print(f"{args.robot} has {args.program} already: delete its files on the smartPAD first (Navigator, "
                  f"the program deselected), or put it under a new name. Nothing written.")
            return 1
        failed = False
        for path in files:
            content = crlf(path.read_bytes())
            why = bridge.write_file(PROGRAM + path.name, content)
            back = bridge.read_file(PROGRAM + path.name)
            ok = not why and same(back, content)
            failed |= not ok
            print(f"{path.name}: {len(content)} bytes, " + ("written and read back the same" if ok else
                  f"NOT written as it should be ({why or 'read back differs or empty'})"))
        if failed:
            print("A failed write can leave an empty file there: delete it on the smartPAD, then put again (in T1).")
        return 1 if failed else 0
    finally:
        bridge.close()


if __name__ == "__main__":
    sys.exit(main())
