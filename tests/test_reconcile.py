"""Offline tests of keeping the modules' AASs in step (deploy/reconcile.py): a module known by its asset, its AASs
kept and updated, marked connected or disconnected, with the AAS server held in memory and the stoppering
module's manifest as its Pi serves it."""
import base64
import copy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
reconcile = pytest.importorskip("reconcile")
modgen = pytest.importorskip("modgen")
pytest.importorskip("modreg.model")

GRACE, FORGET = 30.0, 3600.0


def unb64(text: str) -> str:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)).decode()


class Server:
    """An AAS environment in memory, as modreg's AasServer reaches it."""
    url = "http://aas:8081"

    def __init__(self):
        self.held = {"shells": {}, "submodels": {}}
        self.published = []

    def listing(self, kind, query=None):
        return [copy.deepcopy(item) for item in self.held[kind].values()]

    def publish(self, env):
        for sm in env.get("submodels", []):
            self.held["submodels"][sm["id"]] = copy.deepcopy(sm)
        for shell in env["assetAdministrationShells"]:
            self.held["shells"][shell["id"]] = copy.deepcopy(shell)
            self.published.append(shell["idShort"])
        return []

    def element(self, path):
        _, sm, _, *name = path.split("/")
        found = self.held["submodels"].get(unb64(sm))
        return found, name[0] if name else None

    def get(self, path, query=None):
        sm, name = self.element(path)
        return next((copy.deepcopy(e) for e in (sm or {}).get("submodelElements", []) if e["idShort"] == name), None)

    def call(self, method, path, body=None):
        if method == "DELETE":
            kind, key = path.split("/")
            return 200 if self.held[kind].pop(unb64(key), None) is not None else 404
        sm, name = self.element(path)
        if sm is None:
            return 404
        elements = sm.setdefault("submodelElements", [])
        if method == "POST":
            elements.append(copy.deepcopy(body))
        else:
            elements[[e["idShort"] for e in elements].index(name)] = copy.deepcopy(body)
        return 201

    def registration(self, shell="https://smartproductionlab.aau.dk/aas/StopperingModuleAAS"):
        return reconcile.values(self.get(f"submodels/{reconcile.b64(shell + '/submodels/Variables')}/submodel-elements/Registration") or {})


@pytest.fixture(scope="module")
def manifest():
    from modreg import profile as profiles
    spec = modgen.load(modgen.SPECS / "stoppering.yaml")
    return {"module": "Stoppering", "profiles": profiles.describe_all(spec, "pi")}


@pytest.fixture
def line(tmp_path, monkeypatch):
    placed = []
    monkeypatch.setattr(reconcile, "place_in_aas", lambda aas, shell, table, coordinate, pose: placed.append(pose) or "written")
    server = Server()
    made = lambda: reconcile.Reconciler(server, reconcile.Ledger(tmp_path / "registration.json"),  # noqa: E731
                                        ("http://aas:8081", "https://x/aas/PlanarTableAAS"), grace=GRACE, forget=FORGET)
    return server, made, placed


def plugged(port="Port20", place="west 1"):
    return {"host": "172.20.100.155", "module": "Stoppering", "port": port, "place": place,
            "pose": {"x": -240.0, "y": 240.0, "yaw": 0.0}}


def test_a_new_module_is_published_with_its_components_and_marked_connected(line, manifest):
    server, made, placed = line
    m = plugged()
    events = made().run([m], {0: manifest}, now=1000.0)
    assert sorted(server.published) == ["StopperingArmAAS", "StopperingLinearAxisAAS", "StopperingModuleAAS"]
    assert events[0]["module"] == "Stoppering" and events[0]["done"] == ["published", "placed", "connected"]
    assert server.registration() == {"Connected": "true", "Host": "172.20.100.155", "Port": "Port20",
                                     "Place": "west 1", "Since": "1970-01-01T00:16:40+00:00"}
    assert placed == [m["pose"]]


def test_the_same_module_again_changes_nothing(line, manifest, monkeypatch):
    server, made, placed = line
    made().run([plugged()], {0: manifest}, now=1000.0)
    monkeypatch.setattr(reconcile, "place_in_aas", lambda *a: "there")
    m = plugged()
    assert made().run([m], {0: manifest}, now=1005.0) == []           # a new registration: the ledger is its file
    assert m["aas"] == "up to date" and len(server.published) == 3


def test_a_module_plugged_in_elsewhere_keeps_its_aas_and_gets_its_new_place(line, manifest):
    server, made, placed = line
    made().run([plugged()], {0: manifest}, now=1000.0)
    events = made().run([plugged("Port24", "north 0")], {0: manifest}, now=1100.0)
    assert events[0]["done"] == ["placed", "updated"] and len(server.published) == 3
    assert server.registration()["Port"] == "Port24" and server.registration()["Place"] == "north 0"
    assert server.registration()["Since"] == "1970-01-01T00:16:40+00:00"      # connected all along


def test_a_changed_manifest_replaces_the_aass(line, manifest):
    server, made, _ = line
    made().run([plugged()], {0: manifest}, now=1000.0)
    changed = copy.deepcopy(manifest)
    changed["profiles"][0].setdefault("description", "a new program")
    events = made().run([plugged()], {0: changed}, now=1010.0)
    assert events[0]["done"][0] == "replaced" and len(server.published) == 6


def test_an_aas_gone_from_the_server_is_published_again(line, manifest):
    server, made, _ = line
    made().run([plugged()], {0: manifest}, now=1000.0)
    del server.held["shells"]["https://smartproductionlab.aau.dk/aas/StopperingArmAAS"]
    events = made().run([plugged()], {0: manifest}, now=1010.0)
    assert events[0]["done"][0] == "published" and "StopperingArmAAS" in server.published[3:]


def test_an_aas_of_the_same_asset_under_another_id_is_stale_and_removed(line, manifest):
    server, made, _ = line
    old = {"id": "https://old/aas/Stoppering", "idShort": "StopperingOld",
           "assetInformation": {"globalAssetId": "https://smartproductionlab.aau.dk/assets/StopperingModule"},
           "submodels": [{"keys": [{"type": "Submodel", "value": "https://old/sm/Skills"}]}]}
    server.held["shells"][old["id"]] = old
    server.held["submodels"]["https://old/sm/Skills"] = {"id": "https://old/sm/Skills", "idShort": "Skills"}
    other = {"id": "https://x/aas/Other", "idShort": "Other", "assetInformation": {"globalAssetId": "https://x/assets/Other"}}
    server.held["shells"][other["id"]] = other
    events = made().run([plugged()], {0: manifest}, now=1000.0)
    assert "removed stale StopperingOld" in events[0]["done"]
    assert old["id"] not in server.held["shells"] and "https://old/sm/Skills" not in server.held["submodels"]
    assert other["id"] in server.held["shells"]


def test_a_module_away_past_the_grace_is_disconnected_and_its_aass_stay(line, manifest):
    server, made, _ = line
    made().run([plugged()], {0: manifest}, now=1000.0)
    assert made().run([], {}, now=1000.0 + GRACE - 1) == []          # a reboot's first seconds
    events = made().run([], {}, now=1000.0 + GRACE)
    assert events == [{"asset": "https://smartproductionlab.aau.dk/assets/StopperingModule", "module": "Stoppering",
                       "done": ["disconnected"]}]
    assert server.registration() == {"Connected": "false", "Host": "172.20.100.155", "Port": "", "Place": "",
                                     "Since": "1970-01-01T00:17:10+00:00"}
    assert len(server.held["shells"]) == 3
    assert made().run([], {}, now=1100.0) == []                        # once


def test_a_module_that_answers_without_its_manifest_is_not_away(line, manifest, monkeypatch):
    server, made, _ = line
    made().run([plugged()], {0: manifest}, now=1000.0)
    assert made().run([plugged()], {0: None}, now=1000.0 + GRACE) == []                 # its /aas did not answer
    server.held["shells"].clear()                                                       # to be published again
    monkeypatch.setattr(server, "publish", lambda env: (_ for _ in ()).throw(RuntimeError("HTTP 500")))
    assert made().run([plugged()], {0: manifest}, now=1000.0 + 2 * GRACE) == []          # not written this time
    assert server.registration()["Connected"] == "true"
    assert made().run([], {}, now=1000.0 + 3 * GRACE)[0]["done"] == ["disconnected"]    # gone since


def test_a_module_back_is_connected_again_as_the_same_module(line, manifest):
    server, made, _ = line
    made().run([plugged()], {0: manifest}, now=1000.0)
    made().run([], {}, now=1100.0)
    events = made().run([plugged("Port21", "north 1")], {0: manifest}, now=1200.0)
    assert events[0]["done"] == ["placed", "connected"] and len(server.published) == 3
    assert server.registration()["Connected"] == "true" and server.registration()["Since"] == "1970-01-01T00:20:00+00:00"


def test_a_module_away_past_forget_has_its_aass_removed(line, manifest):
    server, made, _ = line
    made().run([plugged()], {0: manifest}, now=1000.0)
    made().run([], {}, now=1100.0)
    events = made().run([], {}, now=1100.0 + FORGET)
    assert events[0]["done"][0].startswith("removed") and server.held["shells"] == {}
    assert made().ledger.assets == {}


def test_a_module_without_a_manifest_is_left_alone(line):
    server, made, _ = line
    m = plugged()
    assert made().run([m], {0: None}, now=1000.0) == [] and m["aas"] == "no manifest"
    assert server.held["shells"] == {}


def test_an_aas_named_is_removed_with_its_submodels(line, manifest):
    server, made, _ = line
    made().run([plugged()], {0: manifest}, now=1000.0)
    sm = len(server.held["submodels"])
    done = made().remove(["StopperingArmAAS", "Nothing"])
    assert "Nothing: not on the server" in done
    assert "https://smartproductionlab.aau.dk/aas/StopperingArmAAS" not in server.held["shells"]
    assert len(server.held["submodels"]) < sm


def test_a_watch_builds_a_manifests_aass_once(line, manifest, monkeypatch):
    from modreg import model
    server, made, _ = line
    built, build = [], model.build
    monkeypatch.setattr(model, "build", lambda p: built.append(p) or build(p))
    watch = made()
    for now in (1000.0, 1005.0, 1010.0):
        watch.run([plugged()], {0: manifest}, now=now)
    assert len(built) == len(manifest["profiles"]) and len(server.published) == 3
