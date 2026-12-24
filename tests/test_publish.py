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
