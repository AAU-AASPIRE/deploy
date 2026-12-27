"""Offline tests of the registration from the switch (deploy/register.py): the places of places.yaml and
what is written to a module, with the modules' services and the switch replaced by what they answer."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import register  # noqa: E402

TABLE = {"aas": "PlanarTable", "coordinate": "TableBase", "columns": 3, "rows": 4, "flyway": 240.0}


@pytest.mark.parametrize("side, flyway, pose", [
    ("west", 0, {"x": 0.0, "y": 120.0, "yaw": -90.0}),
    ("west", 3, {"x": 0.0, "y": 840.0, "yaw": -90.0}),
    ("south", 1, {"x": 360.0, "y": 0.0, "yaw": 0.0}),
    ("east", 0, {"x": 720.0, "y": 120.0, "yaw": 90.0}),
    ("north", 2, {"x": 600.0, "y": 960.0, "yaw": 180.0}),
])
def test_a_place_is_where_the_module_meets_the_tables_edge(side, flyway, pose):
    assert register.front(TABLE, side, flyway) == pose


@pytest.mark.parametrize("side, flyway, pose", [
    ("south", 1, {"x": 480.0, "y": -240.0, "yaw": 90.0}),      # facing north: its back right corner, X north
    ("west", 3, {"x": -240.0, "y": 720.0, "yaw": 0.0}),        # facing east: X east, Y north
    ("north", 1, {"x": 240.0, "y": 1200.0, "yaw": -90.0}),     # facing south: X south, Y east
    ("east", 0, {"x": 960.0, "y": 240.0, "yaw": 180.0}),       # facing west: X west, Y south
])
def test_a_modules_base_is_its_back_right_corner_x_towards_the_table(side, flyway, pose):
    assert register.pose(TABLE, side, flyway) == pose


def test_a_flyway_past_the_side_is_refused():
    with pytest.raises(ValueError):
        register.pose(TABLE, "south", 3)          # three columns: flyways 0 to 2


def test_the_six_places_wired_round_the_table():
    table, by_port = register.places()
    assert {p: (v["side"], v["flyway"]) for p, v in by_port.items()} == {
        "Port20": ("west", 1), "Port22": ("west", 2), "Port24": ("north", 0), "Port21": ("north", 1),
        "Port23": ("east", 1), "Port19": ("east", 2)}
    assert by_port["Port22"]["pose"] == {"x": -240.0, "y": 480.0, "yaw": 0.0}


class Modules:
    """The modules' services: their positions, and what was put."""

    def __init__(self, positions):
        self.positions, self.put = positions, []

    def ask(self, host, path="/", timeout=1.0):
        return self.positions.get(host) if path == "/position" else None

    def put_position(self, url, json, timeout):
        self.put.append((url, json))
        return type("Answer", (), {"raise_for_status": lambda self: None})()


def test_a_module_is_placed_once_and_not_again(monkeypatch):
    table, by_port = register.places()
    modules = Modules({})
    monkeypatch.setattr(register, "ask", modules.ask)
    monkeypatch.setattr(register.requests, "put", modules.put_position)
    on_switch = [{"mac": "2c:cf:67:28:24:b1", "port": "Port22"}, {"mac": "aa:bb:cc:dd:ee:ff", "port": "Port5"}]
    found = [{"host": "172.20.100.155", "module": "Stoppering", "mac": "2c:cf:67:28:24:b1"},
             {"host": "172.20.100.9", "module": "Other", "mac": "aa:bb:cc:dd:ee:ff"},
             {"host": "172.20.100.10", "module": "Unseen", "mac": "11:22:33:44:55:66"}]
    done = register.register(found, on_switch, table, by_port, write=True)
    assert [(m["port"], m["place"], m["written"]) for m in done] == [
        ("Port22", "west 2", True), ("Port5", None, False), (None, None, False)]
    url, put = modules.put[0]
    assert url == "http://172.20.100.155:8000/position" and put["relative_to"] == ["PlanarTable", "TableBase"]
    modules.positions["172.20.100.155"] = put             # the module keeps it
    again = register.register([dict(found[0])], on_switch, table, by_port, write=True)
    assert again[0]["written"] is False and len(modules.put) == 1


def test_a_host_of_several_modules_has_a_service_for_each(monkeypatch):
    """modpy on the research server answers with its modules, each at /modules/<Module>."""
    answers = {"172.20.100.172": {"module": None, "modules": ["Loading", "Unloading"], "mac": None, "endpoints": []},
               "172.20.100.155": {"module": "Stoppering", "mac": "2c:cf:67:28:24:b1", "endpoints": []}}
    monkeypatch.setattr(register, "ask", lambda host, path="/", timeout=1.0: answers.get(host))
    assert register.services(["172.20.100.172", "172.20.100.155", "172.20.100.9"]) == [
        {"host": "172.20.100.172", "module": "Loading", "mac": None, "path": "/modules/Loading"},
        {"host": "172.20.100.172", "module": "Unloading", "mac": None, "path": "/modules/Unloading"},
        {"host": "172.20.100.155", "module": "Stoppering", "mac": "2c:cf:67:28:24:b1", "path": ""}]


def test_a_robot_module_is_placed_in_its_corner_whatever_its_port(monkeypatch):
    table, by_port = register.places()
    fixed = register.fixed_places()
    assert fixed["Loading"] == {"robot": "KUKA1", "pose": {"x": 0.0, "y": -240.0, "yaw": 90.0}}
    modules = Modules({})
    monkeypatch.setattr(register, "ask", modules.ask)
    monkeypatch.setattr(register.requests, "put", modules.put_position)
    found = [{"host": "172.20.100.172", "module": "Loading", "mac": None, "path": "/modules/Loading"},
             {"host": "172.20.100.172", "module": "Rejecting", "mac": None, "path": "/modules/Rejecting"}]
    done = register.register(found, [], table, by_port, write=True, fixed=fixed)
    assert [(m["place"], m["written"]) for m in done] == [("KUKA1", True), ("KUKA5", True)]
    assert fixed["Rejecting"]["pose"] == {"x": 720.0, "y": 1200.0, "yaw": -90.0}       # between N3 and E4
    url, put = modules.put[0]
    assert url == "http://172.20.100.172:8000/modules/Loading/position"
    assert put["robot"] == "KUKA1" and put["relative_to"] == ["PlanarTable", "TableBase"]


def test_a_dry_run_writes_nothing(monkeypatch):
    table, by_port = register.places()
    modules = Modules({})
    monkeypatch.setattr(register, "ask", modules.ask)
    monkeypatch.setattr(register.requests, "put", modules.put_position)
    found = [{"host": "172.20.100.155", "module": "Stoppering", "mac": "2c:cf:67:28:24:b1"}]
    register.register(found, [{"mac": "2c:cf:67:28:24:b1", "port": "Port22"}], table, by_port, write=False)
    assert modules.put == []


def coordinate(name: str, *values: float) -> dict:
    return {"idShort": name, "modelType": "SubmodelElementCollection", "value": [
        {"idShort": n, "modelType": "Property", "valueType": "xs:double", "value": repr(v)}
        for n, v in zip(("X", "Y", "Z", "Roll", "Pitch", "Yaw"), (*values, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0))]}


class Server:
    """The AAS environment: one module's coordinates, its ModuleBase without RelativeTo (as the lab's are
    before it)."""

    def __init__(self, *elements):
        self.elements = {e["idShort"]: e for e in elements}
        self.puts = []

    def name(self, url):
        assert "/submodel-elements/Measurements.Coordinates." in url
        return url.rsplit(".", 1)[-1]

    def get(self, url, params=None, timeout=None):
        found = self.elements.get(self.name(url))
        return type("Answer", (), {"status_code": 200 if found else 404, "json": lambda _: found,
                                   "raise_for_status": lambda _: None})()

    def put(self, url, json, timeout=None):
        self.puts.append(self.name(url))
        self.elements[self.name(url)] = json
        return type("Answer", (), {"raise_for_status": lambda _: None})()


TABLE_ID = "https://smartproductionlab.aau.dk/aas/PlanarTable"
SHELL = "https://smartproductionlab.aau.dk/aas/StopperingModule"


def test_the_place_goes_into_the_modules_aas_relative_to_the_tables_base_once(monkeypatch):
    pytest.importorskip("modreg.frames")            # before requests is replaced: aas-model may fetch schemas
    server = Server(coordinate("ModuleBase"))
    monkeypatch.setattr(register.requests, "get", server.get)
    monkeypatch.setattr(register.requests, "put", server.put)
    pose = {"x": 0.0, "y": 1200.0, "yaw": -90.0}
    assert register.place_in_aas("http://server:8081", SHELL, TABLE_ID, "TableBase", pose) == "written"
    values = {e["idShort"]: e.get("value") for e in server.elements["ModuleBase"]["value"]}
    assert [float(values[n]) for n in ("X", "Y", "Yaw")] == [0.0, 1200.0, -90.0]
    assert [k["value"] for k in values["RelativeTo"]["keys"]] == [
        f"{TABLE_ID}/submodels/Variables", "Measurements", "Coordinates", "TableBase"]
    assert register.place_in_aas("http://server:8081", SHELL, TABLE_ID, "TableBase", pose) == "there"
    assert server.puts == ["ModuleBase"]


class Answer:
    def __init__(self, status, content=b"", tag=None, kind="application/asset-administration-shell-package"):
        self.status_code, self.ok, self.content = status, status < 400, content
        self.headers = {"Content-Type": kind, **({"ETag": tag} if tag else {})}

    def json(self):
        return json.loads(self.content)


def test_a_modules_aasx_file_is_fetched_again_only_when_it_changed(monkeypatch, capsys):
    aasx = pytest.importorskip("modreg.aasx")
    shell = {"modelType": "AssetAdministrationShell", "id": "https://x/aas/CappingModule", "idShort": "CappingModule", "assetInformation": {
        "assetKind": "Instance", "globalAssetId": "https://x/CappingModule", "assetType": "https://x/Resource/Module/CappingModule"}}
    file, asked = [aasx.write([{"assetAdministrationShells": [shell], "submodels": []}])], []

    def get(url, timeout, headers):
        asked.append((url, headers.get("If-None-Match")))
        tag = f'"{len(file)}"'
        return Answer(304, tag=tag) if headers.get("If-None-Match") == tag else Answer(200, file[-1], tag)

    monkeypatch.setattr(register.requests, "get", get)
    packages, m = register.Packages(), {"host": "172.20.100.156", "module": "Capping", "path": ""}
    first = packages.get(m)
    assert first.module() == "https://x/aas/CappingModule" and packages.get(m) is first
    assert asked == [("http://172.20.100.156:8000/aas", None), ("http://172.20.100.156:8000/aas", '"1"')]
    file.append(b"cut off")
    assert packages.get(m) is None and "Capping: not an AASX file" in capsys.readouterr().err
    assert packages.get(m) is None and capsys.readouterr().err == ""            # said once
    monkeypatch.setattr(register.requests, "get", lambda *a, **k: Answer(404))
    assert packages.get(m) is None


def test_a_module_service_from_before_the_aasx_files_still_registers(monkeypatch):
    pytest.importorskip("modreg.aasx")
    said = {"module": "Capping", "profiles": [{"aas_type": "Component", "id": "c"},
                                             {"aas_type": "Module", "id": "https://x/aas/CappingModule"}]}
    monkeypatch.setattr(register.requests, "get", lambda *a, **k: Answer(200, json.dumps(said).encode(), kind="application/json"))
    found = register.Packages().get({"host": "172.20.100.156", "module": "Capping", "path": ""})
    assert found.module() == "https://x/aas/CappingModule" and found.files == {}


def test_a_switch_that_does_not_answer_leaves_the_last_ports(monkeypatch):
    class Switch:
        answers = [[{"mac": "m", "port": "Port20"}], register.requests.ConnectTimeout("no")]

        def hosts(self):
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
    sw = Switch()
    assert register.switch_hosts(sw) == [{"mac": "m", "port": "Port20"}]
    assert register.switch_hosts(sw) == [{"mac": "m", "port": "Port20"}]
    assert register.switch_hosts(type("Away", (), {"hosts": lambda self: (_ for _ in ()).throw(OSError())})()) == []


def test_an_address_the_switch_forgets_for_a_moment_keeps_its_port():
    class Switch:
        answers = [[{"mac": "a", "port": "Port19"}, {"mac": "b", "port": "Port20"}], [], [{"mac": "a", "port": "Port22"}]]

        def hosts(self):
            return self.answers.pop(0)
    sw = Switch()
    ports = lambda: {h["mac"]: h["port"] for h in register.switch_hosts(sw)}      # noqa: E731
    assert ports() == {"a": "Port19", "b": "Port20"}
    assert ports() == {"a": "Port19", "b": "Port20"}
    assert ports()["a"] == "Port22"                                               # moved: its new port


def test_a_module_that_goes_down_before_its_place_is_written_does_not_end_the_pass(monkeypatch):
    table, by_port = register.places()
    monkeypatch.setattr(register, "ask", lambda *a, **k: None)

    def refused(*args, **kwargs):
        raise register.requests.ConnectionError("refused")
    monkeypatch.setattr(register.requests, "put", refused)
    found = [{"host": "172.20.100.155", "module": "Stoppering", "mac": "m"}]
    done = register.register(found, [{"mac": "m", "port": "Port20"}], table, by_port, write=True)
    assert done[0]["place"] == "west 1" and done[0]["installed"] == "W2" and done[0]["written"] is False


def test_a_watch_goes_on_after_a_pass_that_failed(monkeypatch):
    passes = []

    def once(*args):
        passes.append(1)
        if len(passes) == 1:
            raise RuntimeError("the AAS server is away")
        if len(passes) == 3:
            raise KeyboardInterrupt
        return []
    monkeypatch.setattr(register, "once", once)
    with pytest.raises(KeyboardInterrupt):
        register.main(["--watch", "0.01", "--no-mdns"])
    assert len(passes) == 3
def test_a_module_on_the_cable_and_on_wifi_is_one_module_with_one_address():
    def answers(*hosts):
        return [{"host": h, "module": "Inspection", "mac": "dc:a6:32:00:00:01", "path": ""} for h in hosts]
    robots = [{"host": "172.20.100.172", "module": n, "mac": "aa", "path": f"/modules/{n}"} for n in ("Loading", "Unloading")]
    unknown = [{"host": h, "module": "Filling", "mac": None, "path": ""} for h in ("10.0.0.1", "10.0.0.2")]
    kept = {}
    assert [m["host"] for m in register.one_address(answers(".148"), kept)] == [".148"]
    assert [m["host"] for m in register.one_address(answers(".147", ".148"), kept)] == [".148"]      # it stays
    assert [m["host"] for m in register.one_address(answers(".147"), kept)] == [".147"]
    assert [m["host"] for m in register.one_address(answers(".147", ".148"), kept)] == [".147"]
    assert register.one_address(robots + unknown, kept) == robots + unknown                          # each its own
