"""krl.py against a fake C3 Bridge that keeps files and variables as a controller does: a file is written
only if it is new, and a failed write leaves it empty (as KUKA1's did, 16 Dec 2026)."""
from __future__ import annotations

import socket
import struct
import threading

import krl


class FakeBridge:
    def __init__(self, files=None, variables=None, fail_end=False):
        self.files: dict[str, bytes] = dict(files or {})
        self.variables = dict(variables or {})
        self.fail_end = fail_end
        self.writes = 0
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self):
        self.server.close()

    def _serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        upload, reading = b"", b""
        with conn:
            while True:
                head = conn.recv(5)
                if len(head) < 5:
                    return
                tag, length, kind = struct.unpack(">HHB", head)
                payload = b""
                while len(payload) < length - 1:
                    payload += conn.recv(length - 1 - len(payload))
                data, err, ok = b"", 1, 1
                if kind == 0:
                    n = struct.unpack(">H", payload[:2])[0]
                    name = payload[2:2 + n].decode()
                    value = self.variables.get(name)
                    if value is None:
                        err, ok = 0, 0
                    else:
                        data = struct.pack(">H", len(value)) + value.encode()
                elif kind == krl.LIST:
                    names = sorted(self.files)
                    data = struct.pack(">H", len(names)) + b"".join(krl.wide(n) for n in names)
                elif kind == krl.WRITE_FILE:
                    sub = payload[0]
                    if sub == 1:
                        upload = b""
                    elif sub == 2:
                        upload += payload[9:]
                    elif sub == 4:
                        n = struct.unpack(">H", payload[5:7])[0]
                        name = payload[7:7 + 2 * n].decode("utf-16-le").rsplit("\\", 1)[-1]
                        if name in self.files:
                            err, ok = 0, 0
                        elif self.fail_end:
                            self.files[name] = b""
                            err, ok = 0, 0
                        else:
                            self.files[name] = upload
                            self.writes += 1
                elif kind == krl.READ_FILE:
                    sub = payload[0]
                    if sub == 1:
                        n = struct.unpack(">H", payload[5:7])[0]
                        name = payload[7:7 + 2 * n].decode("utf-16-le").rsplit("\\", 1)[-1]
                        reading = self.files.get(name, b"")
                        data = b"\x01" + struct.pack(">I", len(reading))
                        if not reading:
                            err, ok = 0, 0
                    elif sub == 2:
                        off = struct.unpack(">I", payload[1:5])[0]
                        chunk = reading[off:off + 1000]
                        data = b"\x02" + struct.pack(">II", off, len(chunk)) + chunk
                body = bytes([kind]) + data + struct.pack(">HB", err, ok)
                conn.sendall(struct.pack(">HH", tag, len(body)) + body)


def run(fake, monkeypatch, *argv):
    monkeypatch.setattr(krl, "address", lambda robot: ("127.0.0.1", fake.port))
    return krl.main(list(argv))


def test_a_new_program_is_written_in_crlf_and_read_back(monkeypatch, tmp_path, capsys):
    (tmp_path / "AaspireX.src").write_text("DEF AaspireX ( )\nEND\n")
    (tmp_path / "AaspireX.dat").write_text("DEFDAT AASPIREX\nENDDAT\n")
    monkeypatch.setattr(krl, "KRL", tmp_path)
    fake = FakeBridge()
    try:
        assert run(fake, monkeypatch, "put", "KUKA1", "AaspireX") == 0
    finally:
        fake.close()
    assert fake.files["AaspireX.src"] == b"DEF AaspireX ( )\r\nEND\r\n"
    assert set(fake.files) == {"AaspireX.src", "AaspireX.dat"}
    assert capsys.readouterr().out.count("read back the same") == 2


def test_a_program_already_there_is_never_written_over(monkeypatch, tmp_path, capsys):
    (tmp_path / "AaspireInfeed.src").write_text("DEF AaspireInfeed ( )\nEND\n")
    monkeypatch.setattr(krl, "KRL", tmp_path)
    fake = FakeBridge(files={"AaspireInfeed.src": b"the robot's own\r\n"})
    try:
        assert run(fake, monkeypatch, "put", "KUKA1", "AaspireInfeed") == 1
    finally:
        fake.close()
    assert fake.files["AaspireInfeed.src"] == b"the robot's own\r\n" and fake.writes == 0
    assert "delete its files on the smartPAD first" in capsys.readouterr().out


def test_a_write_the_controller_refuses_is_reported_not_counted(monkeypatch, tmp_path, capsys):
    (tmp_path / "AaspireY.src").write_text("DEF AaspireY ( )\nEND\n")
    monkeypatch.setattr(krl, "KRL", tmp_path)
    fake = FakeBridge(fail_end=True)
    try:
        assert run(fake, monkeypatch, "put", "KUKA1", "AaspireY") == 1
    finally:
        fake.close()
    out = capsys.readouterr().out
    assert "NOT written as it should be" in out and "empty file" in out


def test_get_writes_the_robots_files_into_a_folder(monkeypatch, tmp_path):
    fake = FakeBridge(files={"AaspireInfeed.src": b"DEF AaspireInfeed ( )\r\nEND\r\n"})
    try:
        assert run(fake, monkeypatch, "get", "KUKA1", "AaspireInfeed", "--out", str(tmp_path)) == 0
    finally:
        fake.close()
    assert (tmp_path / "AaspireInfeed.src").read_bytes() == b"DEF AaspireInfeed ( )\r\nEND\r\n"
    assert not (tmp_path / "AaspireInfeed.dat").exists()


def test_the_state_says_what_the_robot_needs_before_its_module_can_run_it():
    ready = {"$MODE_OP": "#AUT", "$PRO_NAME1[]": "AASPIRETRIAL", "$PRO_STATE1": "#P_ACTIVE", "$ON_PATH": "TRUE",
             "$PERI_RDY": "TRUE", "$STOPMESS": "FALSE", "AAS_READY": "TRUE", "AAS_BUSY": "FALSE", "AAS_JOB": "0"}
    assert krl.advice(ready).startswith("waiting for a job")
    assert "green Start key once" in krl.advice({**ready, "$PRO_STATE1": "#P_STOP", "AAS_READY": "TRUE"})
    assert "BCO" in krl.advice({**ready, "$ON_PATH": "FALSE"})
    assert "switch to AUT" in krl.advice({**ready, "$MODE_OP": "#T1"})
    assert "no program selected" in krl.advice({**ready, "$PRO_NAME1[]": ""})
    assert "AaspireVars" in krl.advice({**ready, "AAS_READY": "?"})


def test_the_robots_are_found_in_their_modules_specs():
    assert krl.address("KUKA1") == ("172.20.100.15", 7001)
    assert krl.address("Unloading") == ("172.20.100.14", 7001)
    assert krl.address("kuka5") == ("172.20.100.16", 7000)
