"""Generate the AASs of the modules simulated on this PC (common.MODULES: filling, stoppering, capping, inspection, and the
robots' loading, unloading and rejecting; each the module and its components): modreg on aseptic-line's specs, OPC UA at host.docker.internal and the module's port (the DMP
runs in Docker), placed on the table as aas-model's module of that name is: its base where that module's ModuleBase is,
relative to the planar table's TableBase (the line's frame; since 17 Dec against the table's left edge, as the web UI's
Configurator places a module: its back right corner, X towards the table).

The point is that module's too (D81): where the vial is on a shuttle at the module, 30 mm in from the table's edge, its X
at the module. The spec's is where the agents send a shuttle's centre, whose mount they do not know yet.

A robot's module takes a unit from a nest to a shuttle or back. modreg writes a capability from what the spec says of it, and
a spec knows no nest and no carrier: its Loading would need the vial on the shuttle already and change nothing. So what these
three do is described as aas-model's modules describe it (``described``); how they are called stays the generated module's.

A module that fills, stoppers or caps uses up a liquid, stoppers or caps. Its program does not know how many it has, so its
spec does not say it and modreg does not write it: what it is loaded with, how much is left and what each call takes come
from aas-model's module too (``stocked``, plan D84). So does the place of the line it stands at (``held``, plan D85).

    python slice/generate_modules.py .cache/modules-aas
    python slice/generate_modules.py .cache/modules-aas --module filling
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import common
from modgen import load, spec_file
from modgen.spec import Location
from modreg import model, profile as profiles
from modreg.frames import at, coordinates, place


def aas_models(module: common.Module):
    """aas-model's module at the same place."""
    from aas_model.resource_instances import RESOURCE_FACTORIES
    from aas_model.resource_instances.modules.filling_module import filling_module
    return {**RESOURCE_FACTORIES, "fillingModule": filling_module}[module.example]()


def placed(env: dict, module: common.Module) -> dict:
    """``env`` with its base where aas-model's module of that name has it, relative to the same coordinate (the planar
    table's TableBase), and its point where that module has its own."""
    example = aas_models(module).variables.Measurements.value["Coordinates"].coordinate
    base, point = example["ModuleBase"], example[module.example_point]
    keys = [k.value for k in base.RelativeTo.value.key]
    value = lambda axis: float(getattr(base, axis).value) if getattr(base, axis, None) is not None else 0.0
    env = place(env, "ModuleBase", (keys[0].removesuffix("/submodels/Variables"), keys[-1]),
                Location(x=value("X"), y=value("Y"), rz=value("Yaw")))
    found = coordinates(env)
    for axis in ("X", "Y", "Yaw"):
        at(found[module.point], axis)["value"] = getattr(point, axis).value
        if axis != "Yaw" and "LinearAxisOrigin" in found:      # the tool on the axis is above the vial
            at(found["LinearAxisOrigin"], axis)["value"] = getattr(point, axis).value
    return env


def capabilities(env: dict) -> dict[tuple[str, str], dict]:
    """The capabilities an AAS describes, by their set and idShort."""
    description = next(s for s in env["submodels"] if s["idShort"] == "CapabilityDescription")
    return {(held["idShort"], c["idShort"]): c for held in description["submodelElements"] for c in held["value"]}


def child(of: dict | None, *names: str) -> dict | None:
    """The element at ``names`` below ``of``; None where there is none."""
    for name in names:
        of = next((e for e in of["value"] if e.get("idShort") == name), None) if of else None
    return of


MATERIAL_AMOUNT = f"{common.SEM}MaterialAmount"


def about(term: dict) -> str | None:
    """The property a relation or an effect is about: its Fluent's meaning (None for a OneOf)."""
    said = (child(term, "Term_00") or {}).get("supplementalSemanticIds") or []
    return said[0]["keys"][-1]["value"] if said else None


HELD = ("MaterialLoad", "Installation")


def held(env: dict, module: common.Module) -> dict:
    """``env`` with what people do to the module, as aas-model's module of that name says it: what it is loaded with and the place
    of the line it stands at (Parameters/MaterialLoad and Installation), what is known of the two (Variables/Knowledge), and the
    mappings that put the one into the other. A module that has neither (the unloading robot's) stays as it is."""
    from aas_model.resource_template.resources import stock
    from publish import environment
    theirs, ours = ({s["idShort"]: s for s in of["submodels"]} for of in (env, environment(aas_models(module))))
    parameters = ours.get("Parameters") or {"submodelElements": []}     # where it stands on the table is its base (placed)
    parameters["submodelElements"] = [e for e in parameters["submodelElements"] if e["idShort"] in HELD]
    if not parameters["submodelElements"]:
        return env
    knowledge = lambda of: next(e for e in of["Variables"]["submodelElements"] if e["idShort"] == "Knowledge")  # noqa: E731
    knowledge(theirs)["value"] += [v for v in knowledge(ours)["value"] if v["idShort"] in {*stock(), "InstalledAt"}]
    env["submodels"].append(parameters)
    shell = env["assetAdministrationShells"][0]
    shell["submodels"].append({**shell["submodels"][0], "keys": [{"type": "Submodel", "value": parameters["id"]}]})
    mappings = lambda of: of["AssetInterfacesMappingConfiguration"]["submodelElements"][0]["value"]  # noqa: E731
    mirrored = [m for m in mappings(ours) if f'"{parameters["id"]}"' in json.dumps(m)]
    if len(mirrored) != len(parameters["submodelElements"]):
        raise ValueError(f"{module.capability}: {len(mirrored)} mappings for {[e['idShort'] for e in parameters['submodelElements']]}")
    mappings(theirs).extend(mirrored)
    return env


def stocked(env: dict, module: common.Module) -> dict:
    """``env`` with what aas-model's module of that name says its capability needs and takes of the material it uses up. A term that
    reads a variable of the call reads the generated module's: the one its effects read for the same property (the unit's
    FillWeight is the weight the call answers, whatever each names it)."""
    from publish import environment
    example = environment(aas_models(module))
    offered = ("OfferedCapabilities", module.capability)
    generated, stated = capabilities(env)[offered], capabilities(example)[offered]

    def read(capability: dict) -> dict[str, list]:
        """What each End effect that takes over a variable of the call reads, by the property it changes."""
        end = child(capability, "CapabilityRelations", "EffectSet", "End")
        values = {about(t): child(t, "Term_01") for t in end["value"]}
        return {p: v["value"]["keys"] for p, v in values.items() if v and v["modelType"] == "ReferenceElement"
                and any(k["type"] == "Operation" for k in v["value"]["keys"])}

    called, variables = read(generated), read(stated)
    own = {json.dumps(keys): called[p] for p, keys in variables.items() if p in called and p != MATERIAL_AMOUNT}

    def of_the_call(element):
        if isinstance(element, list):
            return [of_the_call(e) for e in element]
        if not isinstance(element, dict):
            return element
        keys = element.get("keys")
        if keys and any(k["type"] == "Operation" for k in keys):
            if json.dumps(keys) not in own:
                raise ValueError(f"{module.capability}: no effect of the module says which variable is aas-model's {keys[-1]['value']}")
            return {**element, "keys": own[json.dumps(keys)]}
        return {k: of_the_call(v) for k, v in element.items()}

    relations = child(generated, "CapabilityRelations")
    for of, phase in (("ConditionSet", "Pre"), ("EffectSet", "Start"), ("EffectSet", "End")):
        example_phase = child(stated, "CapabilityRelations", of, phase)
        terms = [of_the_call(t) for t in example_phase["value"] if about(t) == MATERIAL_AMOUNT] if example_phase else []
        if not terms:
            continue
        into = child(relations, of, phase)
        if into is None:
            into = {**example_phase, "value": []}
            child(relations, of)["value"].insert(0, into)
        for term in terms:
            into["value"].append({**term, "idShort": f"Term_{len(into['value']):02d}"})
            for subject in child(stated, "SubjectSet")["value"]:        # one only these terms name (the liquid's density)
                if f'"{subject["idShort"]}"' in json.dumps(term) and child(generated, "SubjectSet", subject["idShort"]) is None:
                    child(generated, "SubjectSet")["value"].append(subject)
    return env


def described(env: dict, module: common.Module, given: dict[str, float]) -> dict:
    """``env`` with its capabilities described as aas-model's module of that name describes them: who takes part
    (SubjectSet), what they need and change, and their nominal duration. What calls them stays: the skill that realizes each,
    its SkillInvocation, and that the module serves the task meanwhile (the Invariant). ``given``: the skill's parameters that
    are no choice of the plan's (a Range would be one), with the values sent."""
    from publish import environment

    def put(into: dict, name: str, element: dict | None) -> None:
        into["value"] = [e for e in into["value"] if e["idShort"] != name] + ([element] if element else [])

    def at_the_point(element):
        """The example's references to its point, to the generated module's."""
        if isinstance(element, list):
            return [at_the_point(e) for e in element]
        if not isinstance(element, dict):
            return element
        keys = [k.get("value") for k in element.get("keys", [])]
        if keys[-2:] == ["Coordinates", module.example_point]:
            return {**element, "keys": [*element["keys"][:-1], {**element["keys"][-1], "value": module.point}]}
        return {k: at_the_point(v) for k, v in element.items()}

    theirs, ours = capabilities(env), capabilities(at_the_point(environment(aas_models(module))))
    if theirs.keys() != ours.keys():
        raise ValueError(f"{module.capability}: the module offers {sorted(theirs)}, aas-model's {sorted(ours)}")
    for key, generated in theirs.items():
        relations, stated = child(generated, "CapabilityRelations"), child(ours[key], "CapabilityRelations")
        invariant = child(child(relations, "ConditionSet"), "Invariant")
        put(generated, "SubjectSet", child(ours[key], "SubjectSet"))
        for name in ("ConditionSet", "EffectSet", "Duration"):
            put(relations, name, child(stated, name))
        if invariant is not None:
            put(child(relations, "ConditionSet"), "Invariant", invariant)
    properties = child(theirs["OfferedCapabilities", module.capability], "PropertySet")
    for name, value in given.items():
        held = child(child(properties, name), "Value")
        for bound in ("min", "max"):
            held.pop(bound, None)
        held.update(modelType="Property", valueType="xs:double", value=str(float(value)))
    return env


def generate(name: str, host: str) -> list[dict]:
    """The AAS environments of a module, the module's first."""
    module = common.MODULES[name]
    spec = load(spec_file(name))
    # Landed on its scale or under its press (D81). Stated here, not in the spec, until the agents land a shuttle too.
    stated = {"at": module.point, "landed": module.landed}
    capability = spec.capabilities[module.capability].model_copy(update=stated)
    update = {"capabilities": {**spec.capabilities, module.capability: capability}}
    if module.type:
        update["aas"] = spec.aas.model_copy(update={"derived_from": module.type})
    if module.described:
        # A shuttle stands there for the module's process: its place is state, as at the other modules (D36).
        point = spec.points[module.point].model_copy(update={"meaning": "ProcessingPoint"})
        update["points"] = {**spec.points, module.point: point}
    spec = spec.model_copy(update=update)
    target = "pc" if "pc" in spec.targets else next(iter(spec.targets))
    envs = [model.build(p) for p in profiles.describe_all(spec, target, spec_path=common.spec_path(name),
                                                         opcua=f"opc.tcp://{host}:{module.opcua}")]
    env = placed(envs[0], module)
    if module.described:
        # Which slot of which nest: 0, the robot's program counts them (the spec's default).
        given = {p: decl.default for p, decl in spec.composites[module.capability].parameters.items()}
        env = described(env, module, given)
    if module.stock:
        env = stocked(env, module)
    env = held(env, module)
    return [env, *envs[1:]]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="folder for the AAS environments (one JSON file each)")
    parser.add_argument("--module", action="append", choices=common.MODULES, help="only this one (repeatable)")
    parser.add_argument("--host", default="host.docker.internal", help="where the modules are, from the DMP")
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    for name in args.module or common.MODULES:
        for env in generate(name, args.host):
            aas = env["assetAdministrationShells"][0]
            (args.out / f"{aas['idShort']}.json").write_text(json.dumps(env, indent=1), encoding="utf-8")
            print(aas["idShort"], aas["id"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
