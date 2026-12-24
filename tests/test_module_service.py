"""Offline tests of the module service (deploy/module_service/service.py): its AASX file, its position and how
it judges its health, with Docker, FORTE's OPC UA server and the Pi replaced by what they answer."""
import asyncio
from pathlib import Path
import sys

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "module_service"))
import service  # noqa: E402

BOOT = (';<Request ID="1" Action="CREATE"><FB Name="RES" Type="iec61499::system::EMB_RES" /></Request>\n'
        'RES;<Request ID="2" Action="CREATE"><FB Name="Stoppering_pi.Occupation" Type="modlib::MOD_Occupation" /></Request>\n'
        'RES;<Request ID="3" Action="CREATE"><FB Name="Stoppering_pi.Module" Type="modlib::MOD_StateManager" /></Request>\n')
RUNNING = [{"name": "forte", "image": "forte-pi:3.3.0", "state": "running", "status": "Up 3 hours", "restarts": 0,
            "started": "2026-12-11T08:57:08Z"},
           {"name": "manifest", "image": "busybox:1.36", "state": "running", "status": "Up 3 hours", "restarts": 0,
            "started": "2026-12-11T08:57:08Z"}]
MODULE = {"name": "Stoppering", "state": "Execute", "occupied": True, "homed": {"LinearAxis": True},
          "skills": {"Home": "Succeeded", "Stoppering": "Idle"}}


@pytest.fixture
def pi(tmp_path, monkeypatch):
    """A Pi whose FORTE runs the stoppering program; ``pi`` holds what each part answers."""
    (tmp_path / "Stoppering.aasx").write_bytes(b"PK the file")
    (tmp_path / "forte.fboot").write_text(BOOT)
    monkeypatch.setattr(service, "PACKAGES", tmp_path)
    monkeypatch.setattr(service, "BOOT", tmp_path / "forte.fboot")
    monkeypatch.setattr(service, "DATA", tmp_path / "data")
    monkeypatch.setattr(service, "_last", None)
    answers = {"containers": [dict(c) for c in RUNNING], "ports": {4840: True, 61499: True}, "module": dict(MODULE),
               "pi": {"temperature_c": 55.0, "disk_used": 0.4}}

    async def containers():
        if answers["containers"] is None:
            raise OSError("no socket")
        return answers["containers"]

    async def listening(port):
        return answers["ports"][port]

    async def read():
        if answers["module"] is None:
            raise TimeoutError
        return answers["module"]

    monkeypatch.setattr(service, "containers", containers)
    monkeypatch.setattr(service, "listening", listening)
    monkeypatch.setattr(service.MODULE, "read", read)
    monkeypatch.setattr(service, "pi", lambda: answers["pi"])
    return answers


def health(client):
    service._last = None
    return client.get("/health").json()


def test_the_modules_aasx_file_is_its_aas_and_names_it(pi, tmp_path):
    client = TestClient(service.app)
    answer = client.get("/aas")
    assert answer.content == b"PK the file" and answer.headers["content-type"] == service.AASX
    assert client.get("/").json()["module"] == "Stoppering"
    had = client.get("/aas", headers={"If-None-Match": answer.headers["etag"]})
    assert had.status_code == 304 and had.content == b""
    (tmp_path / "Stoppering.aasx").write_bytes(b"PK another file")
    assert client.get("/aas", headers={"If-None-Match": answer.headers["etag"]}).content == b"PK another file"


def test_no_aasx_file_is_a_404(pi, tmp_path):
    (tmp_path / "Stoppering.aasx").unlink()
    assert TestClient(service.app).get("/aas").status_code == 404


def test_the_position_is_kept_as_the_registration_put_it(pi, tmp_path):
    client = TestClient(service.app)
    assert client.get("/position").status_code == 404
    put = {"port": "Port18", "side": "west", "flyway": 0, "pose": {"x": 0, "y": 120, "yaw": -90}, "set_by": "register.py"}
    assert client.put("/position", json=put).status_code == 200
    kept = client.get("/position").json()
    assert kept["pose"] == {"x": 0.0, "y": 120.0, "yaw": -90.0} and kept["relative_to"] == ["PlanarTable", "TableBase"]
    assert kept["at"]                                  # stamped when it was put
    assert (tmp_path / "data" / "position.json").exists()


def test_a_running_module_is_ok(pi):
    found = health(TestClient(service.app))
    assert found["status"] == "ok" and found["problems"] == []
    assert found["program"]["application"] == "Stoppering_pi" and found["program"]["blocks"] == 3
    assert found["module"]["state"] == "Execute" and found["ports"] == {"opcua": True, "management": True}


@pytest.mark.parametrize("change, status, problem", [
    (lambda a: a["containers"][0].update(state="exited"), "down", "FORTE's container exited"),
    (lambda a: a["ports"].update({4840: False}), "down", "OPC UA (4840) not answering"),
    (lambda a: a["module"].update(state="Aborted"), "degraded", "module Aborted"),
    (lambda a: a.update(module=None), "degraded", "the module's state not readable over OPC UA"),
    (lambda a: a["containers"][1].update(state="restarting"), "degraded", "container manifest restarting"),
    (lambda a: a.update(containers=None), "degraded", "Docker not readable"),
    (lambda a: a["pi"].update(temperature_c=84.0), "degraded", "Pi at 84 C"),
    (lambda a: a["pi"].update(disk_used=0.95), "degraded", "disk 95% used"),
])
def test_what_makes_a_module_degraded_or_down(pi, change, status, problem):
    change(pi)
    found = health(TestClient(service.app))
    assert found["status"] == status and problem in found["problems"]


def test_an_inspection_module_says_what_its_camera_service_says(pi, monkeypatch):
    pi["containers"].append({**RUNNING[0], "name": "camera"})
    said = [["SideCamera: no image from the camera 0"], []]

    async def camera():
        return [f"camera {p}" for p in said[0]]
    monkeypatch.setattr(service, "CAMERA", "http://127.0.0.1:1/health")
    found = health(TestClient(service.app))
    assert found["status"] == "degraded" and found["problems"] == ["the camera service does not answer"]
    monkeypatch.setattr(service, "camera", camera)
    assert health(TestClient(service.app))["problems"] == ["camera SideCamera: no image from the camera 0"]
    said.pop(0)
    assert health(TestClient(service.app))["status"] == "ok"


@pytest.mark.parametrize("state", ["Stopped", "Stopping", "Idle", "Execute"])
def test_a_module_stopped_or_running_is_ok(pi, state):
    pi["module"].update(state=state)
    found = health(TestClient(service.app))
    assert found["status"] == "ok" and found["problems"] == []


def test_no_program_is_down(pi, tmp_path):
    (tmp_path / "forte.fboot").unlink()
    found = health(TestClient(service.app))
    assert found["status"] == "down" and "no program deployed" in found["problems"]


def test_the_states_are_the_generated_programs():
    library = pytest.importorskip("modgen.library")
    assert service.STATES == library.STATES and service.SKILL_STATES == library.SKILL_STATES


class Node:
    """An OPC UA node as asyncua's client gives it: a browse name and children."""
    def __init__(self, name, *children):
        self.name, self.children = name, list(children)

    async def read_browse_name(self):
        return type("QualifiedName", (), {"Name": self.name})

    async def get_children(self):
        return self.children


def test_without_an_aasx_file_the_module_is_the_object_with_a_module(pi, tmp_path, monkeypatch):
    """FORTE puts Aliases and Locations below /Objects ahead of the program's own object (Filling, 15 Dec)."""
    (tmp_path / "Stoppering.aasx").unlink()
    objects = Node("Objects", Node("Server", Node("ServerStatus")), Node("Aliases", Node("Topics")), Node("Locations"),
                   Node("Filling", Node("Occupation"), Node("Module", Node("State"))))

    class Client:
        def __init__(self, url, timeout):
            self.nodes = type("Nodes", (), {"objects": objects})

        async def connect(self):
            pass

    monkeypatch.setitem(sys.modules, "asyncua", type(sys)("asyncua"))
    sys.modules["asyncua"].Client = Client
    reader = service.Module("opc.tcp://127.0.0.1:4840")
    asyncio.run(reader.connect())
    assert reader.name == "Filling"


def test_it_announces_itself_by_mdns_for_the_registration(pi, monkeypatch):
    pytest.importorskip("zeroconf")
    monkeypatch.setattr(service, "address", lambda: "172.20.100.155")
    monkeypatch.setattr(service, "mac", lambda: "2c:cf:67:28:24:b1")
    monkeypatch.setattr(service.socket, "gethostname", lambda: "stoppering-pi")
    info = service.announcement()
    assert info.type == "_aaspire-module._tcp.local." and info.name == "stoppering-pi._aaspire-module._tcp.local."
    assert info.port == 8000 and info.parsed_addresses() == ["172.20.100.155"]
    assert info.decoded_properties == {"module": "Stoppering", "mac": "2c:cf:67:28:24:b1", "path": "/"}
    monkeypatch.setattr(service, "address", lambda: None)
    assert service.announcement() is None                   # no network yet: no announcement
