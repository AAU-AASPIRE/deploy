"""Offline tests of the registration from the switch (deploy/register.py): the places of places.yaml and
what is written to a module, with the modules' services and the switch replaced by what they answer."""
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import register  # noqa: E402

TABLE = {"aas": "PlanarTableAAS", "coordinate": "TableBase", "columns": 3, "rows": 4, "flyway": 240.0}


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
    ("south", 1, {"x": 240.0, "y": -240.0, "yaw": 0.0}),       # the footprint's least corner, the table's axes
    ("west", 3, {"x": -240.0, "y": 720.0, "yaw": 0.0}),
    ("north", 1, {"x": 240.0, "y": 960.0, "yaw": 0.0}),
    ("east", 0, {"x": 720.0, "y": 0.0, "yaw": 0.0}),
])
def test_a_modules_base_is_its_footprints_corner_nearest_the_tables_base(side, flyway, pose):
    assert register.pose(TABLE, side, flyway) == pose


def test_a_flyway_past_the_side_is_refused():
    with pytest.raises(ValueError):
        register.pose(TABLE, "south", 3)          # three columns: flyways 0 to 2


def test_the_four_modules_stand_round_the_top_left_corner():
    table, by_port = register.places()
    assert {p: (v["side"], v["flyway"]) for p, v in by_port.items()} == {
        "Port19": ("west", 2), "Port18": ("west", 3), "Port17": ("north", 0), "Port23": ("north", 1)}
    assert by_port["Port18"]["pose"] == {"x": -240.0, "y": 720.0, "yaw": 0.0}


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
    on_switch = [{"mac": "2c:cf:67:28:24:b1", "port": "Port18"}, {"mac": "aa:bb:cc:dd:ee:ff", "port": "Port5"}]
    found = [{"host": "172.20.100.155", "module": "Stoppering", "mac": "2c:cf:67:28:24:b1"},
             {"host": "172.20.100.9", "module": "Other", "mac": "aa:bb:cc:dd:ee:ff"},
             {"host": "172.20.100.10", "module": "Unseen", "mac": "11:22:33:44:55:66"}]
    done = register.register(found, on_switch, table, by_port, write=True)
    assert [(m["port"], m["place"], m["written"]) for m in done] == [
        ("Port18", "west 3", True), ("Port5", None, False), (None, None, False)]
    url, put = modules.put[0]
    assert url == "http://172.20.100.155:8000/position" and put["relative_to"] == ["PlanarTableAAS", "TableBase"]
    modules.positions["172.20.100.155"] = put             # the module keeps it
    again = register.register([dict(found[0])], on_switch, table, by_port, write=True)
    assert again[0]["written"] is False and len(modules.put) == 1


def test_a_dry_run_writes_nothing(monkeypatch):
    table, by_port = register.places()
    modules = Modules({})
    monkeypatch.setattr(register, "ask", modules.ask)
    monkeypatch.setattr(register.requests, "put", modules.put_position)
    found = [{"host": "172.20.100.155", "module": "Stoppering", "mac": "2c:cf:67:28:24:b1"}]
    register.register(found, [{"mac": "2c:cf:67:28:24:b1", "port": "Port18"}], table, by_port, write=False)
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


TABLE_ID = "https://smartproductionlab.aau.dk/aas/PlanarTableAAS"
SHELL = "https://smartproductionlab.aau.dk/aas/StopperingModuleAAS"


def test_the_place_goes_into_the_modules_aas_relative_to_the_tables_base_once(monkeypatch):
    pytest.importorskip("modreg.frames")            # before requests is replaced: aas-model may fetch schemas
    server = Server(coordinate("ModuleBase"))
    monkeypatch.setattr(register.requests, "get", server.get)
    monkeypatch.setattr(register.requests, "put", server.put)
    pose = {"x": -240.0, "y": 720.0, "yaw": 0.0}
    assert register.place_in_aas("http://server:8081", SHELL, TABLE_ID, "TableBase", pose) == "written (1)"
    values = {e["idShort"]: e.get("value") for e in server.elements["ModuleBase"]["value"]}
    assert [float(values[n]) for n in ("X", "Y", "Yaw")] == [-240.0, 720.0, 0.0]
    assert [k["value"] for k in values["RelativeTo"]["keys"]] == [
        f"{TABLE_ID}/submodels/Variables", "Measurements", "Coordinates", "TableBase"]
    assert register.place_in_aas("http://server:8081", SHELL, TABLE_ID, "TableBase", pose) == "there"
    assert server.puts == ["ModuleBase"]


def test_a_modules_points_are_turned_from_its_spec_for_the_side_it_is_on(monkeypatch):
    """The press point 120 along the module's front and 300 towards the table (its spec, its own frame):
    on the west side 300 east and 120 north of the base; plugged in on the north side, 120 east and 60
    south of it. A point the server's AAS does not have is not written."""
    frames = pytest.importorskip("modreg.frames")
    variables = f"{SHELL}/submodels/Variables"
    own = {"assetAdministrationShells": [{"idShort": "StopperingModuleAAS", "id": SHELL, "assetInformation": {}}],
           "submodels": [{"idShort": "Variables", "id": variables, "submodelElements": [
               {"idShort": "Measurements", "value": [{"idShort": "Coordinates", "value": [
                   coordinate("ModuleBase"), coordinate("Press", 120.0, 300.0, 50.0), coordinate("Extra", 1.0)]}]}]}]}
    for name in ("Press", "Extra"):
        own = frames.place(own, name, (SHELL, "ModuleBase"), SimpleNamespace(
            **{k: float(at["value"]) for k, at in zip(("x", "y", "z", "rx", "ry", "rz"), frames.coordinates(own)[name]["value"])}))
    server = Server(coordinate("ModuleBase"), coordinate("Press", 120.0, 300.0, 50.0))
    monkeypatch.setattr(register.requests, "get", server.get)
    monkeypatch.setattr(register.requests, "put", server.put)
    west = register.place_in_aas("http://server:8081", SHELL, TABLE_ID, "TableBase", {"x": -240.0, "y": 720.0, "yaw": 0.0},
                                 own, register.YAW["west"], (240.0, 240.0))
    press = lambda: [float(e["value"]) for e in server.elements["Press"]["value"][:3]]   # noqa: E731
    assert west == "written (2)" and press() == [300.0, 120.0, 50.0] and "Extra" not in server.elements
    register.place_in_aas("http://server:8081", SHELL, TABLE_ID, "TableBase", {"x": 0.0, "y": 960.0, "yaw": 0.0},
                          own, register.YAW["north"], (240.0, 240.0))
    assert press() == [120.0, -60.0, 50.0]


def test_the_modules_aas_is_the_one_its_manifest_names():
    manifest = {"module": "Capping", "profiles": [{"aas_type": "Component", "id": "c"},
                                                 {"aas_type": "Module", "id": "https://x/aas/CappingModuleAAS"}]}
    assert register.module_aas(manifest) == "https://x/aas/CappingModuleAAS"
    assert register.module_aas(None) is None
