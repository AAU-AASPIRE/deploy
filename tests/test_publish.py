"""publish.py --retire-old: the AASs named as before 21 Dec go, kept in a file, with a word on the orders that name them."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
publish = pytest.importorskip("publish")
from modreg.service import b64      # noqa: E402

BASE = "https://smartproductionlab.aau.dk/aas"


class Server:
    url = "http://aas:8081"

    def __init__(self):
        order = {"id": "urn:order/info", "idShort": "OrderInformation", "submodelElements": [
            {"idShort": "Name", "value": "vial3"}, {"idShort": "Status", "value": "Released"},
            {"idShort": "Product", "value": {"type": "ExternalReference", "keys": [{"type": "GlobalReference", "value": f"{BASE}/Vial2mLAAS"}]}}]}
        self.held = {"submodels": {order["id"]: order, f"{BASE}/Vial2mLAAS/submodels/Nameplate": {"id": f"{BASE}/Vial2mLAAS/submodels/Nameplate"}},
                     "shells": {}}
        for name, sm in (("Vial2mLAAS", f"{BASE}/Vial2mLAAS/submodels/Nameplate"), ("Vial2mL", None), ("Order_1", order["id"])):
            self.held["shells"][f"{BASE}/{name}"] = {"id": f"{BASE}/{name}", "idShort": name,
                                                     "submodels": [{"keys": [{"value": sm}]}] if sm else []}

    def listing(self, kind, query=None):
        return list(self.held[kind].values())

    def get(self, path, query=None):
        return next((v for k, v in self.held["submodels"].items() if path == f"submodels/{b64(k)}"), None)

    def call(self, method, path, body=None):
        kind, key = path.split("/")
        item = next((k for k in self.held[kind] if b64(k) == key), None)
        return 404 if self.held[kind].pop(item, None) is None else 204


def test_the_old_aass_are_listed_and_only_removed_when_told(tmp_path, capsys):
    server = Server()
    publish.retire(server, False, tmp_path)
    said = capsys.readouterr().out
    assert "Vial2mLAAS" in said and "--retire-old" in said and len(server.held["shells"]) == 3
    assert "order vial3 is Released and names" in said
    publish.retire(server, True, tmp_path)
    assert sorted(s["idShort"] for s in server.held["shells"].values()) == ["Order_1", "Vial2mL"]
    kept = json.loads(next(tmp_path.glob("retired-aas-*.json")).read_text(encoding="utf-8"))
    assert [s["idShort"] for s in kept["assetAdministrationShells"]] == ["Vial2mLAAS"] and len(kept["submodels"]) == 1
    assert list(server.held["submodels"]) == ["urn:order/info"]


def test_a_module_published_again_keeps_what_somebody_loaded_it_with():
    from aas_model.resource_instances import RESOURCE_FACTORIES
    module = publish.environment(RESOURCE_FACTORIES["stopperingModule"]())
    parameters = next(s for s in module["submodels"] if s["idShort"] == "Parameters")

    def load(env: dict) -> dict:
        elements = next(s for s in env["submodels"] if s["idShort"] == "Parameters")["submodelElements"]
        return {e["idShort"]: e.get("value") for e in next(e for e in elements if e["idShort"] == "MaterialLoad")["value"]}

    def starts_with(env: dict) -> float:
        known = next(e for e in next(s for s in env["submodels"] if s["idShort"] == "Variables")["submodelElements"]
                     if e["idShort"] == "Knowledge")
        amount = next(v for v in known["value"] if v["idShort"] == "MaterialAmount")
        return float(next(e for e in amount["value"] if e["idShort"] == "Initial")["value"])

    server = Server()
    assert publish.as_people_left_it(server, module) == module                      # not on the server: as it is described
    refilled = json.loads(json.dumps(parameters))
    for element in next(e for e in refilled["submodelElements"] if e["idShort"] == "MaterialLoad")["value"]:
        element.update({"Lot": {"value": f"{BASE}/RubberStopper13LotB"}, "Amount": {"value": "40.0"},
                        "LoadedBy": {"value": "an operator"}}.get(element["idShort"], {}))
    server.held["submodels"][parameters["id"]] = refilled
    again = publish.as_people_left_it(server, module)
    assert load(again) == {**load(module), "Lot": f"{BASE}/RubberStopper13LotB", "Amount": "40.0", "LoadedBy": "an operator"}
    assert starts_with(again) == 40.0 and starts_with(module) == 100.0          # the description itself is not changed
    # As it was before it had a load, and an AAS without one: published as they are.
    refilled["submodelElements"] = [e for e in refilled["submodelElements"] if e["idShort"] != "MaterialLoad"]
    assert publish.as_people_left_it(server, module) == module
    assert publish.as_people_left_it(server, {"submodels": []}) == {"submodels": []}


def test_how_much_fits_in_is_the_modules_to_say_not_what_somebody_loaded():
    from aas_model.resource_instances import RESOURCE_FACTORIES
    module = publish.environment(RESOURCE_FACTORIES["loadingModule"]())
    parameters = next(s for s in module["submodels"] if s["idShort"] == "Parameters")

    def load(submodel: dict) -> dict:
        return {e["idShort"]: e.get("value") for e in next(e for e in submodel["submodelElements"] if e["idShort"] == "MaterialLoad")["value"]}

    held = json.loads(json.dumps(parameters))                   # as it was before anybody said how much fits in, with 7 vials loaded
    before = next(e for e in held["submodelElements"] if e["idShort"] == "MaterialLoad")
    before["value"] = [{**e, "value": "7.0"} if e["idShort"] == "Amount" else e for e in before["value"] if e["idShort"] != "Capacity"]
    server = Server()
    server.held["submodels"][parameters["id"]] = held
    again = load(next(s for s in publish.as_people_left_it(server, module)["submodels"] if s["idShort"] == "Parameters"))
    assert again == {**load(parameters), "Amount": "7.0"} and again["Capacity"] == "25.0"


def test_a_module_published_again_stays_where_somebody_put_it():
    from aas_model.resource_instances import RESOURCE_FACTORIES
    from aas_model.resource_template.resources import place_iri
    module = publish.environment(RESOURCE_FACTORIES["stopperingModule"]())
    sm = lambda env, name: next(s for s in env["submodels"] if s["idShort"] == name)  # noqa: E731
    child = lambda of, name: next(e for e in of if e["idShort"] == name)["value"]  # noqa: E731
    place = lambda env: next(e for e in child(sm(env, "Parameters")["submodelElements"], "Installation") if e["idShort"] == "Place")  # noqa: E731
    base = lambda env: {e["idShort"]: e for e in child(child(child(sm(env, "Variables")["submodelElements"], "Measurements"), "Coordinates"), "ModuleBase")}  # noqa: E731
    assert place(module)["value"] == place_iri("N1")
    server, moved = Server(), json.loads(json.dumps(module))
    place(moved)["value"] = place_iri("E3")
    base(moved)["X"]["value"], base(moved)["Yaw"]["value"] = "960.0", "180.0"
    server.held["submodels"] = {s["id"]: s for s in moved["submodels"]}
    again = publish.as_people_left_it(server, module)
    assert place(again)["value"] == place_iri("E3")
    assert (base(again)["X"]["value"], base(again)["Yaw"]["value"]) == ("960.0", "180.0") != (base(module)["X"]["value"], base(module)["Yaw"]["value"])


def test_a_description_that_knows_no_place_takes_none_away():
    """A module described from its spec alone (modreg, a Pi's own package) states its load, empty, and no Installation."""
    from aas_model.resource_instances import RESOURCE_FACTORIES
    from aas_model.resource_template.resources import place_iri
    module = publish.environment(RESOURCE_FACTORIES["stopperingModule"]())
    parameters = lambda env: next(s for s in env["submodels"] if s["idShort"] == "Parameters")["submodelElements"]  # noqa: E731
    server, alone = Server(), json.loads(json.dumps(module))
    server.held["submodels"] = {s["id"]: s for s in module["submodels"]}
    parameters(alone)[:] = [e for e in parameters(alone) if e["idShort"] == "MaterialLoad"]
    again = publish.as_people_left_it(server, alone)
    assert sorted(e["idShort"] for e in parameters(again)) == ["Installation", "MaterialLoad"]
    kept = next(e for e in parameters(again) if e["idShort"] == "Installation")
    assert next(e for e in kept["value"] if e["idShort"] == "Place")["value"] == place_iri("N1")
    assert [e["idShort"] for e in parameters(alone)] == ["MaterialLoad"]           # the description itself is not changed


def test_every_lot_a_module_is_loaded_with_is_published():
    """And the part it is a lot of: an order cannot be checked against one the server does not have."""
    from aas_model.resource_instances import RESOURCE_FACTORIES
    published = {env["assetAdministrationShells"][0]["id"]: env for env in publish.parts_and_lots().values()}
    child = lambda of, name: next(e for e in of if e["idShort"] == name)["value"]  # noqa: E731
    for name in ("stopperingModule", "cappingModule"):
        module = publish.environment(RESOURCE_FACTORIES[name]())
        parameters = next(s for s in module["submodels"] if s["idShort"] == "Parameters")
        held = child(parameters["submodelElements"], "MaterialLoad")
        lot = published[child(held, "Lot")]
        assert publish.derived(lot) in published and publish.derived(lot) == child(held, "Material")
