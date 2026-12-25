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


def described(env: dict, module: common.Module, given: dict[str, float]) -> dict:
    """``env`` with its capabilities described as aas-model's module of that name describes them: who takes part
    (SubjectSet), what they need and change, and their nominal duration. What calls them stays: the skill that realizes each,
    its SkillInvocation, and that the module serves the task meanwhile (the Invariant). ``given``: the skill's parameters that
    are no choice of the plan's (a Range would be one), with the values sent."""
    from publish import environment

    def capabilities(of: dict) -> dict[tuple[str, str], dict]:
        description = next(s for s in of["submodels"] if s["idShort"] == "CapabilityDescription")
        return {(held["idShort"], c["idShort"]): c for held in description["submodelElements"] for c in held["value"]}

    def child(of: dict, name: str) -> dict | None:
        return next((e for e in of["value"] if e["idShort"] == name), None)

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
