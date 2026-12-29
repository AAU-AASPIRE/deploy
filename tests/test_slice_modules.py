"""The AASs of the modules simulated on this PC (slice/generate_modules.py): a robot's module is called as Martin's program
has it and does what aas-model's module does, so that the planner can load, unload and reject with it."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

pytest.importorskip("aas_model")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "slice"))
common = pytest.importorskip("common")
if not (common.WORKSPACE / "aseptic-line" / "cell" / "modules" / "python").is_dir():
    pytest.skip("aseptic-line is not beside this repository", allow_module_level=True)

LAB = common.SEM


def child(element: dict, *names: str) -> dict:
    for name in names:
        element = next(e for e in element.get("value", element.get("submodelElements")) if e["idShort"] == name)
    return element


def test_a_robots_module_does_what_aas_models_does_and_is_called_as_its_program_is():
    from generate_modules import generate
    module, *components = generate("loading", "plc")
    shell = module["assetAdministrationShells"][0]
    assert shell["id"].endswith("/aas/LoadingModule") and shell["derivedFrom"]["keys"][0]["value"].endswith("/types/LoadingModule")
    assert len(components) == 2                                        # the robot and its gripper
    sm = {s["idShort"]: s for s in module["submodels"]}
    loading = child(sm["CapabilityDescription"], "OfferedCapabilities", "Loading")
    relations = child(loading, "CapabilityRelations")
    # From the nest to the shuttle, as its type says it; the spec knows neither.
    assert {s["idShort"] for s in child(loading, "SubjectSet")["value"]} == {"Resource", "Unit", "Task", "Shuttle", "Nest"}
    assert f"{LAB}HeldBy" in json.dumps(child(relations, "EffectSet", "End"))
    # Called as the generated module: its Start under the task's session, which the module has to serve meanwhile.
    inputs = child(relations, "SkillInvocation", "Inputs")["value"]
    sent = {child(i, "Variable")["value"]["keys"][-1]["value"]: child(i, "ValueReference")["value"]["keys"][-2:]
            for i in inputs if any(e["idShort"] == "ValueReference" for e in i["value"])}
    assert set(sent) == {"Session", "Nest"} and sent["Session"][-1]["value"] == "Task"
    assert child(relations, "ConditionSet", "Invariant")["value"]
    # From which nest is fixed, and which slot follows from how many pieces are left of a full one (D92): not the plan's to choose.
    assert float(child(loading, "PropertySet", "Nest", "Value")["value"]) == 1.0 and "Slot" not in {
        p["idShort"] for p in child(loading, "PropertySet")["value"]}
    slot = next(child(i, "Formula") for i in inputs if child(i, "Variable")["value"]["keys"][-1]["value"] == "Slot")
    assert child(slot, "Text")["value"] == "$0 - $1"
    assert [a["second"]["keys"][-1]["value"] for a in child(slot, "Arguments")["value"]] == ["Capacity", "MaterialAmount"]
    # Where the shuttle stands: the module's own point, its place kept as state.
    said = json.dumps(relations)
    assert '"value": "Place"' in said and '"value": "Process"' not in said
    assert {"PlaceX", "PlaceY", "PlaceYaw"} <= {v["idShort"] for v in child(sm["Variables"], "Knowledge")["value"]}


def test_the_unloading_module_counts_the_places_of_its_nest():
    from generate_modules import generate
    module, *_ = generate("unloading", "plc")
    sm = {s["idShort"]: s for s in module["submodels"]}
    nest = next(e for e in sm["Parameters"]["submodelElements"] if e["idShort"] == "NestPlaces")
    assert float(child(nest, "Capacity")["value"]) == 25.0
    assert "Initial" not in {e["idShort"] for e in child(sm["Variables"], "Knowledge", "PlacesTaken")["value"]}     # until somebody has looked
    relations = child(sm["CapabilityDescription"], "OfferedCapabilities", "Unloading", "CapabilityRelations")
    slot = next(child(i, "Formula") for i in child(relations, "SkillInvocation", "Inputs")["value"]
                if child(i, "Variable")["value"]["keys"][-1]["value"] == "Slot")
    assert child(slot, "Text")["value"] == "$0" and f"{LAB}PlacesTaken" in json.dumps(slot)


def terms(relations: dict, held: str, phase: str) -> list[dict]:
    """The terms of a phase about how much the module has left."""
    found = next((e for e in child(relations, held)["value"] if e["idShort"] == phase), {"value": []})
    return [t for t in found["value"] if f"{LAB}MaterialAmount" in json.dumps(t.get("value", [{}])[0])]


def operands(term: dict) -> list[str]:
    """What a term's operand reads or says."""
    operand = child(term, "Term_01")
    if operand["modelType"] == "SubmodelElementCollection":
        return [a["second"]["keys"][-1]["value"] for a in child(operand, "Arguments")["value"]]
    return [operand["value"]["keys"][-1]["value"] if operand["modelType"] == "ReferenceElement" else operand["value"]]


def unresolved(env: dict) -> list[str]:
    """The references to an element of the module's own that is not there."""
    submodels = {s["id"]: s for s in env["submodels"]}
    missing = []

    def walk(element) -> None:
        if isinstance(element, list):
            for e in element:
                walk(e)
        elif isinstance(element, dict):
            keys = element.get("keys") or []
            if keys and keys[0]["value"] in submodels and keys[0]["type"] == "Submodel":
                at = submodels[keys[0]["value"]].get("submodelElements", [])
                for key in keys[1:]:
                    variables = [] if isinstance(at, list) else [v["value"] for kind in ("inputVariables", "outputVariables",
                                                                                          "inoutputVariables") for v in at.get(kind) or []]
                    children = at if isinstance(at, list) else variables or at.get("value") or []
                    at = next((e for i, e in enumerate(children) if key["value"] in (e.get("idShort"), str(i))), None)
                    if at is None:
                        missing.append("/".join(k["value"] for k in keys))
                        break
            for e in element.values():
                walk(e)

    walk(env["submodels"])
    return missing


@pytest.mark.parametrize("name, needs, takes, corrects, subjects", [
    ("filling", ["RequiredFillVolume"], ["Volume"], ["FillWeight", "RequiredDensity", "Volume"], {"RequiredDensity"}),
    ("stoppering", ["1.0"], ["1.0"], None, set()),
    ("capping", ["1.0"], ["1.0"], None, set()),
])
def test_a_module_that_uses_up_a_material_says_what_it_holds_and_takes_of_it(name, needs, takes, corrects, subjects):
    """Its program knows nothing of it, so its spec does not say it; what the filling module weighs corrects the count."""
    from generate_modules import generate
    module = generate(name, "plc")[0]
    sm = {s["idShort"]: s for s in module["submodels"]}
    load = {e["idShort"]: e.get("value") for e in child(sm["Parameters"], "MaterialLoad")["value"]}
    assert load["Material"] and load["Lot"] and float(load["Amount"]) > 0
    assert {e["idShort"] for e in sm["Parameters"]["submodelElements"]} == {"MaterialLoad", "Installation"}
    assert sm["Parameters"]["id"] in [r["keys"][-1]["value"] for r in module["assetAdministrationShells"][0]["submodels"]]
    known = {v["idShort"]: v for v in child(sm["Variables"], "Knowledge")["value"]}
    assert len(known) == len(child(sm["Variables"], "Knowledge")["value"])                # the type's, and what it is loaded with once
    assert {"Material", "MaterialLot", "MaterialAmount"} <= known.keys()
    assert float(child(known["MaterialAmount"], "Initial")["value"]) == float(load["Amount"])
    offered = child(sm["CapabilityDescription"], "OfferedCapabilities", common.MODULES[name].capability)
    relations = child(offered, "CapabilityRelations")
    (left,), (used,), measured = (terms(relations, *of) for of in (("ConditionSet", "Pre"), ("EffectSet", "Start"), ("EffectSet", "End")))
    assert (operands(left), operands(used)) == (needs, takes)
    assert [operands(t) for t in measured] == ([corrects] if corrects else [])
    assert subjects <= {s["idShort"] for s in child(offered, "SubjectSet")["value"]}
    for held in child(relations, "ConditionSet")["value"] + child(relations, "EffectSet")["value"]:
        names = [t["idShort"] for t in held["value"]]
        assert len(names) == len(set(names)), held["idShort"]
    assert unresolved(module) == []


@pytest.mark.parametrize("name, place", [("filling", "W3"), ("stoppering", "N1"), ("capping", "N2"), ("inspection", "E2")])
def test_a_module_that_can_be_moved_says_at_which_place_of_the_line_it_stands(name, place):
    """And the state store is told (InstalledAt): what a changeover is planned with. A robot's module is bolted to its place."""
    from aas_model.resource_template.resources import place_iri
    from generate_modules import generate
    module = generate(name, "plc")[0]
    sm = {s["idShort"]: s for s in module["submodels"]}
    said = {e["idShort"]: e.get("value") for e in child(sm["Parameters"], "Installation")["value"]}
    assert said["Place"] == place_iri(place)
    assert "InstalledAt" in {v["idShort"] for v in child(sm["Variables"], "Knowledge")["value"]}
    mappings = sm["AssetInterfacesMappingConfiguration"]["submodelElements"][0]["value"]
    assert sum(f'"{sm["Parameters"]["id"]}"' in json.dumps(m) for m in mappings) == len(sm["Parameters"]["submodelElements"])
    assert unresolved(module) == []


def test_a_robots_module_has_no_place_to_be_moved_from():
    from generate_modules import generate
    for name, holds in (("loading", "MaterialLoad"), ("unloading", "NestPlaces")):
        sm = {s["idShort"]: s for s in generate(name, "plc")[0]["submodels"]}
        assert [e["idShort"] for e in sm["Parameters"]["submodelElements"]] == [holds]


def test_the_loading_module_is_loaded_with_the_vials_and_uses_one_up_per_unit():
    """As the stoppering module with its stoppers (D89): the nest they stand in is only where it takes them from."""
    from generate_modules import generate
    from modplan.execution import read, starts
    from publish import aas_model_instances
    module = generate("loading", "plc")[0]
    nest = aas_model_instances()["InputNest"]
    env = {k: [*module[k], *nest[k]] for k in ("assetAdministrationShells", "submodels")}
    assert unresolved(module) == []
    assert starts(read(env)) == [nest["assetAdministrationShells"][0]["id"]]
    load = {e["idShort"]: e.get("value") for e in child({"value": [s for s in module["submodels"] if s["idShort"] == "Parameters"][0]["submodelElements"]}, "MaterialLoad")["value"]}
    assert load["Material"].endswith("/aas/Vial19x65") and float(load["Amount"]) == float(load["Capacity"]) == 25     # a full nest
