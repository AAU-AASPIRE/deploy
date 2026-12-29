"""Offline test of the AASX files of the line's assets (deploy/packages.py)."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
packages = pytest.importorskip("packages")
pytest.importorskip("aas_model")
pytest.importorskip("rdflib")

if not packages.ONTOLOGY.is_dir():
    pytest.skip("the ontologies are not beside this repository", allow_module_level=True)


def test_there_is_a_file_of_every_asset_of_the_line():
    assert {"Filling", "Stoppering", "Stoppering2", "Capping", "Inspection", "Loading", "Unloading", "Rejecting", "PlanarTable", "AAUFillingLine"} == set(packages.assets())


@pytest.mark.parametrize("name, holds", [("Filling", {"FillingModule", "FillingElectricalBox", "FillingPowerSupply12V", "FillingStage", "FillingPump"}),
                                         ("Rejecting", {"RejectingModule", "RejectingRobot", "RejectingRobotController", "RejectingBoxFixture", "RejectBin"}),
                                         ("AAUFillingLine", {"AAUFillingLine"})])
def test_a_file_holds_the_asset_and_all_its_parts(name, holds, tmp_path, monkeypatch):
    from modreg import aasx
    monkeypatch.setenv("AASPIRE_CAD", "nowhere")                            # the lab's CAD is not public
    size, count, wrong, _ = packages.pack(name, packages.assets()[name], "localhost", tmp_path)
    shells = aasx.read((tmp_path / f"{name}.aasx").read_bytes()).shells()
    assert wrong == [] and size.startswith(f"{name}.aasx (") and count == len(shells)
    assert holds <= {env["assetAdministrationShells"][0]["idShort"] for env in shells}


def test_a_name_that_is_none_is_refused(tmp_path, capsys):
    with pytest.raises(SystemExit):
        packages.main(["Bottling", "--out", str(tmp_path)])
    assert "no asset Bottling; there are" in capsys.readouterr().err
