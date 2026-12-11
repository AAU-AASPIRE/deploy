"""Offline tests of the registration from the switch (deploy/register.py): the places of places.yaml and
what is written to a module, with the modules' services and the switch replaced by what they answer."""
from pathlib import Path
import sys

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
    assert register.pose(TABLE, side, flyway) == pose


def test_a_flyway_past_the_side_is_refused():
    with pytest.raises(ValueError):
        register.pose(TABLE, "south", 3)          # three columns: flyways 0 to 2


def test_the_example_places_the_four_modules_round_the_bottom_left_corner():
    table, by_port = register.places()
    assert {p: (v["side"], v["flyway"]) for p, v in by_port.items()} == {
        "Port19": ("west", 1), "Port18": ("west", 0), "Port17": ("south", 0), "Port23": ("south", 1)}
    assert by_port["Port18"]["pose"] == {"x": 0.0, "y": 120.0, "yaw": -90.0}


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
        ("Port18", "west 0", True), ("Port5", None, False), (None, None, False)]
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
