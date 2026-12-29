"""Offline tests of keeping the modules' AASs in step (deploy/reconcile.py): a module known by its asset, its AASs
kept and updated, marked connected or disconnected, with the AAS server held in memory and the stoppering
module's AASX file as its Pi serves it."""
import base64
import copy
import json
from pathlib import Path
import re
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
        self.published, self.files = [], {}

    def listing(self, kind, query=None):
        return [copy.deepcopy(item) for item in self.held[kind].values()]

    def publish(self, env, files=None):
        self.files.update(files or {})
        for sm in env.get("submodels", []):
            self.held["submodels"][sm["id"]] = copy.deepcopy(sm)
        for shell in env["assetAdministrationShells"]:
            self.held["shells"][shell["id"]] = copy.deepcopy(shell)
            self.published.append(shell["idShort"])
        return []

    def element(self, path):
        _, sm, *name = path.split("/")                   # a submodel, or submodel-elements/<name> of it
        found = self.held["submodels"].get(unb64(sm))
        return found, name[1] if len(name) > 1 else None

    def get(self, path, query=None):
        sm, name = self.element(path)
        if name is None:
            return copy.deepcopy(sm)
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

    def registration(self, shell="https://smartproductionlab.aau.dk/aas/StopperingModule"):
        return reconcile.values(self.get(f"submodels/{reconcile.b64(shell + '/submodels/Variables')}/submodel-elements/Registration") or {})


@pytest.fixture(scope="module")
def profiles():
    from modreg import profile
    return profile.describe_all(modgen.load(modgen.SPECS / "stoppering.yaml"), "pi")


@pytest.fixture(scope="module")
def package(profiles):
    """The module's AASX file, read: with drawings for pictures and without CAD, which is not public."""
    from modreg import aasx
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("AASPIRE_CAD", "nowhere")
        return aasx.read(aasx.of(profiles, "Stoppering"))


@pytest.fixture
def line(tmp_path, monkeypatch):
    placed = []
    monkeypatch.setattr(reconcile, "place_in_aas", lambda aas, shell, table, coordinate, pose: placed.append(pose) or "written")
    server = Server()
    made = lambda: reconcile.Reconciler(server, reconcile.Ledger(tmp_path / "registration.json"),  # noqa: E731
                                        ("http://aas:8081", "https://x/aas/PlanarTable"), grace=GRACE, forget=FORGET)
    return server, made, placed


def plugged(port="Port20", place="west 1", installed="W2"):
    return {"host": "172.20.100.155", "module": "Stoppering", "port": port, "place": place, "installed": installed,
            "pose": {"x": -240.0, "y": 240.0, "yaw": 0.0}}


def test_a_new_module_is_published_with_its_components_and_marked_connected(line, package):
    server, made, placed = line
    m = plugged()
    events = made().run([m], {0: package}, now=1000.0)
    assert {"StopperingArm", "StopperingLinearAxis", "StopperingModule", "StopperingElectricalBox", "BoxLatch"} < set(server.published)
    assert "/aasx/files/stoppering.svg" in server.files
    assert events[0]["module"] == "Stoppering" and events[0]["done"] == ["published", "placed", "connected"]
    assert server.registration() == {"Connected": "true", "Host": "172.20.100.155", "Port": "Port20",
                                     "Place": "west 1", "Since": "1970-01-01T00:16:40+00:00"}
    assert placed == [m["pose"]]


def test_the_same_module_again_changes_nothing(line, package, monkeypatch):
    server, made, placed = line
    made().run([plugged()], {0: package}, now=1000.0)
    monkeypatch.setattr(reconcile, "place_in_aas", lambda *a: "there")
    m = plugged()
    assert made().run([m], {0: package}, now=1005.0) == []           # a new registration: the ledger is its file
    assert m["aas"] == "up to date" and len(server.published) == len(package.shells())


def test_a_module_plugged_in_elsewhere_keeps_its_aas_and_gets_its_new_place(line, package):
    server, made, placed = line
    made().run([plugged()], {0: package}, now=1000.0)
    events = made().run([plugged("Port24", "north 0")], {0: package}, now=1100.0)
    assert events[0]["done"] == ["placed", "updated"] and len(server.published) == len(package.shells())
    assert server.registration()["Port"] == "Port24" and server.registration()["Place"] == "north 0"
    assert server.registration()["Since"] == "1970-01-01T00:16:40+00:00"      # connected all along


def test_a_module_is_said_to_be_installed_where_it_is_plugged_in(line, package):
    from aas_model.resource_template.resources import place_iri
    server, made, _ = line
    made().run([plugged()], {0: package}, now=1000.0)                         # its AAS has no Installation: nothing to say
    aas = "https://smartproductionlab.aau.dk/aas/StopperingModule"
    server.held["submodels"][f"{aas}/submodels/Parameters"] = {"id": f"{aas}/submodels/Parameters", "submodelElements": [
        {"idShort": "Installation", "value": [{"idShort": "Place", "value": place_iri("Storage")}, {"idShort": "PlacedAt", "value": ""},
                                              {"idShort": "PlacedBy", "value": "Operator1"}]}]}
    said = lambda: reconcile.values(server.held["submodels"][f"{aas}/submodels/Parameters"]["submodelElements"][0])  # noqa: E731
    assert "installed" in made().run([plugged()], {0: package}, now=1100.0)[0]["done"]
    assert said() == {"Place": place_iri("W2"), "PlacedAt": "1970-01-01T00:18:20+00:00", "PlacedBy": "registration"}
    made().run([], {}, now=1100.0 + GRACE)                                    # without power it still stands there
    assert said()["Place"] == place_iri("W2")
    made().run([plugged("Port21", "north 1", "N2")], {0: package}, now=1300.0)
    assert said()["Place"] == place_iri("N2")
    # An operator takes it to the storage, and says so while it still answers. It is not forgotten there.
    element = server.held["submodels"][f"{aas}/submodels/Parameters"]["submodelElements"][0]["value"][0]
    element["value"] = place_iri("Storage")
    made().run([plugged("Port21", "north 1", "N2")], {0: package}, now=1310.0)
    made().run([], {}, now=1310.0 + GRACE)
    assert made().run([], {}, now=1310.0 + GRACE + 2 * FORGET) == [] and said()["Place"] == place_iri("Storage")
    made().run([plugged("Port21", "north 1", "N2")], {0: package}, now=20000.0)                    # back where it was
    assert said()["Place"] == place_iri("N2")


def test_a_changed_file_replaces_the_aass(line, package):
    server, made, _ = line
    made().run([plugged()], {0: package}, now=1000.0)
    changed = copy.deepcopy(package)
    changed.files["/aasx/files/stoppering.svg"] += b"<!-- another picture -->"
    events = made().run([plugged()], {0: changed}, now=1010.0)
    assert events[0]["done"][0] == "replaced" and len(server.published) == 2 * len(package.shells())


def test_a_module_registered_again_keeps_what_it_was_loaded_with(line, package):
    """Its file says it holds nothing: what is in it only the person who loaded it knows."""
    server, made, _ = line
    made().run([plugged()], {0: package}, now=1000.0)
    module = "https://smartproductionlab.aau.dk/aas/StopperingModule"
    lot = lambda: next(e for e in next(e for e in server.held["submodels"][f"{module}/submodels/Parameters"]["submodelElements"]  # noqa: E731
                                       if e["idShort"] == "MaterialLoad")["value"] if e["idShort"] == "Lot")
    assert not lot().get("value")
    lot()["value"] = f"{module}LotB"
    ledger = made()
    next(iter(ledger.ledger.assets.values()))["digest"] = "another"                 # its file changed since
    assert "replaced" in ledger.run([plugged()], {0: package}, now=1100.0)[0]["done"]
    assert lot()["value"] == f"{module}LotB"


def test_an_aas_gone_from_the_server_is_published_again(line, package):
    server, made, _ = line
    made().run([plugged()], {0: package}, now=1000.0)
    del server.held["shells"]["https://smartproductionlab.aau.dk/aas/StopperingArm"]
    events = made().run([plugged()], {0: package}, now=1010.0)
    assert events[0]["done"][0] == "published" and "StopperingArm" in server.published[3:]


def test_an_aas_of_the_same_asset_under_another_id_is_stale_and_removed(line, package):
    server, made, _ = line
    old = {"id": "https://old/aas/Stoppering", "idShort": "StopperingOld",
           "assetInformation": {"globalAssetId": "https://smartproductionlab.aau.dk/aas/StopperingModule"},
           "submodels": [{"keys": [{"type": "Submodel", "value": "https://old/sm/Skills"}]}]}
    server.held["shells"][old["id"]] = old
    server.held["submodels"]["https://old/sm/Skills"] = {"id": "https://old/sm/Skills", "idShort": "Skills"}
    other = {"id": "https://x/aas/Other", "idShort": "Other", "assetInformation": {"globalAssetId": "https://x/assets/Other"}}
    server.held["shells"][other["id"]] = other
    events = made().run([plugged()], {0: package}, now=1000.0)
    assert "removed stale StopperingOld" in events[0]["done"]
    assert old["id"] not in server.held["shells"] and "https://old/sm/Skills" not in server.held["submodels"]
    assert other["id"] in server.held["shells"]


def test_a_module_away_past_the_grace_is_disconnected_and_its_aass_stay(line, package):
    server, made, _ = line
    made().run([plugged()], {0: package}, now=1000.0)
    assert made().run([], {}, now=1000.0 + GRACE - 1) == []          # a reboot's first seconds
    events = made().run([], {}, now=1000.0 + GRACE)
    assert events == [{"asset": "https://smartproductionlab.aau.dk/aas/StopperingModule", "module": "Stoppering",
                       "done": ["disconnected"]}]
    assert server.registration() == {"Connected": "false", "Host": "172.20.100.155", "Port": "", "Place": "",
                                     "Since": "1970-01-01T00:17:10+00:00"}
    assert len(server.held["shells"]) == len(package.shells())
    assert made().run([], {}, now=1100.0) == []                        # once


def test_a_module_that_answers_without_its_file_is_not_away(line, package, monkeypatch):
    server, made, _ = line
    made().run([plugged()], {0: package}, now=1000.0)
    assert made().run([plugged()], {0: None}, now=1000.0 + GRACE) == []                 # its /aas did not answer
    server.held["shells"].clear()                                                       # to be published again
    monkeypatch.setattr(server, "publish", lambda *given: (_ for _ in ()).throw(RuntimeError("HTTP 500")))
    assert made().run([plugged()], {0: package}, now=1000.0 + 2 * GRACE) == []          # not written this time
    assert server.registration()["Connected"] == "true"
    assert made().run([], {}, now=1000.0 + 3 * GRACE)[0]["done"] == ["disconnected"]    # gone since


def test_a_module_back_is_connected_again_as_the_same_module(line, package):
    server, made, _ = line
    made().run([plugged()], {0: package}, now=1000.0)
    made().run([], {}, now=1100.0)
    events = made().run([plugged("Port21", "north 1")], {0: package}, now=1200.0)
    assert events[0]["done"] == ["placed", "connected"] and len(server.published) == len(package.shells())
    assert server.registration()["Connected"] == "true" and server.registration()["Since"] == "1970-01-01T00:20:00+00:00"


def test_a_module_away_past_forget_has_its_aass_removed(line, package):
    server, made, _ = line
    made().run([plugged()], {0: package}, now=1000.0)
    made().run([], {}, now=1100.0)
    events = made().run([], {}, now=1100.0 + FORGET)
    assert events[0]["done"][0].startswith("removed") and server.held["shells"] == {}
    assert made().ledger.assets == {}


def test_a_part_that_modules_share_stays_until_the_last_of_them_is_gone(line, package):
    """The latch of the electrical boxes has one AAS for its type, in the file of every module."""
    from modreg import aasx, profile
    server, made, _ = line
    latch, arm, pump = (f"https://smartproductionlab.aau.dk/aas/{name}" for name in ("BoxLatch", "StopperingArm", "FillingPump"))
    filling = aasx.read(aasx.of(profile.describe_all(modgen.load(modgen.SPECS / "filling.yaml"), "pi"), "Filling"))
    other = {**plugged("Port24", "north 0", "N2"), "module": "Filling", "host": "172.20.100.156"}
    made().run([plugged(), other], {0: package, 1: filling}, now=1000.0)
    made().run([other], {0: filling}, now=1100.0)
    made().run([other], {0: filling}, now=1100.0 + FORGET)
    assert arm not in server.held["shells"] and {latch, pump} < set(server.held["shells"])
    assert f"{latch}/submodels/HierarchicalStructures" in server.held["submodels"]
    made().run([], {}, now=1200.0 + FORGET)
    made().run([], {}, now=1200.0 + 2 * FORGET)
    assert server.held == {"shells": {}, "submodels": {}}


def test_a_module_without_an_aasx_file_is_left_alone(line):
    server, made, _ = line
    m = plugged()
    assert made().run([m], {0: None}, now=1000.0) == [] and m["aas"] == "no AASX file"
    assert server.held["shells"] == {}


def test_an_aas_named_is_removed_with_its_submodels(line, package):
    server, made, _ = line
    made().run([plugged()], {0: package}, now=1000.0)
    sm = len(server.held["submodels"])
    done = made().remove(["StopperingArm", "Nothing"])
    assert "Nothing: not on the server" in done
    assert "https://smartproductionlab.aau.dk/aas/StopperingArm" not in server.held["shells"]
    assert len(server.held["submodels"]) < sm


def test_a_module_whose_service_was_not_updated_is_registered_from_its_profiles(line, profiles, monkeypatch):
    """A module service from before the AASX files answers with the profiles; the AASs are built once for as long as they stay."""
    from modreg import model
    server, made, _ = line
    built, build = [], model.build
    monkeypatch.setattr(model, "build", lambda p: built.append(p) or build(p))
    monkeypatch.setattr(reconcile.Manifest, "_built", {})
    watch = made()
    for now in (1000.0, 1005.0, 1010.0):
        watch.run([plugged()], {0: reconcile.Manifest.of({"module": "Stoppering", "profiles": profiles})}, now=now)
    assert len(built) == len(profiles) and len(server.published) == 3
    assert reconcile.Manifest.of({"module": None}) is None


def test_a_modules_file_is_hashed_once(line, package, monkeypatch):
    server, made, _ = line
    hashed, digest = [], type(package).digest
    monkeypatch.setattr(type(package), "digest", lambda self: hashed.append(1) or digest(self))
    watch = made()
    for now in (1000.0, 1005.0, 1010.0):
        watch.run([plugged()], {0: package}, now=now)
    assert len(hashed) == 1 and len(server.published) == len(package.shells())


def old_profiles(profiles):
    """The profiles as a Pi from before 21 Dec has them: every AAS called ...AAS, its asset under /assets/."""
    names = [p["id_short"] for p in profiles]
    text = json.dumps(profiles)
    for name in names:
        text = re.sub(rf"\b{name}\b", f"{name}AAS", text)
    old = json.loads(text)
    for name, profile in zip(names, old):
        profile["global_asset_id"] = f"https://smartproductionlab.aau.dk/assets/{name}"
    return old


def test_a_module_that_still_uses_the_old_names_gets_the_aas_of_today(line, profiles):
    """Without this the lab server would have had every module twice after its AASs were published anew."""
    server, made, _ = line
    base = "https://smartproductionlab.aau.dk/aas"
    for name in ("StopperingModuleAAS", "StopperingArmAAS", "PlanarTableAAS"):
        server.held["shells"][f"{base}/{name}"] = {
            "id": f"{base}/{name}", "idShort": name, "submodels": [{"keys": [{"value": f"{base}/{name}/submodels/Variables"}]}],
            "assetInformation": {"globalAssetId": f"https://smartproductionlab.aau.dk/assets/{name.removesuffix('AAS')}"}}
        server.held["submodels"][f"{base}/{name}/submodels/Variables"] = {"id": f"{base}/{name}/submodels/Variables"}
    manifest = reconcile.Manifest.of({"module": "Stoppering", "profiles": old_profiles(profiles)})
    events = made().run([plugged()], {0: manifest}, now=1000.0)
    assert "removed stale StopperingModuleAAS" in events[0]["done"]
    assert sorted(server.held["shells"]) == [f"{base}/{n}" for n in ("PlanarTableAAS", "StopperingArm", "StopperingLinearAxis", "StopperingModule")]
    assert not re.search(r"Stoppering\w*AAS\b|/assets/Stoppering", json.dumps(server.held))
    assert server.registration()["Connected"] == "true"
    assert [s["idShort"] for s in reconcile.old_names(server.listing("shells"))] == ["PlanarTableAAS"]      # publish.py's to retire


def test_a_module_of_an_older_model_is_connected_with_the_aas_published_for_it(line, profiles, package, capsys):
    """The lab's modules of 24 Dec: their profiles hold what today's aas-model does not take."""
    server, made, placed = line
    old = old_profiles(profiles)
    old[0]["nameplate"] = {"ManufacturerProductDesignation": {"value": {"en": "Stoppering module"}}, "OfAnOlderModel": 1}
    manifest = reconcile.Manifest.of({"module": "Stoppering", "profiles": old})
    m = plugged()
    assert made().run([m], {0: manifest}, now=1000.0) == [] and "publish.py" in m["aas"]        # nothing published for it yet
    for env in package.shells():
        server.publish(env)
    there = len(server.published)
    events = made().run([plugged()], {0: manifest}, now=1005.0)
    assert events[0]["done"] == ["placed", "connected"] and len(server.published) == there
    assert server.registration()["Port"] == "Port20" and placed
    assert "older aas-model" in capsys.readouterr().err
