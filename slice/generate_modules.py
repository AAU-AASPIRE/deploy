"""Generate the AASs of the modules simulated on this PC (common.MODULES: filling, stoppering, capping, inspection, and the
robots' loading, unloading and rejecting; each the module and its components): modreg on aseptic-line's specs, OPC UA at host.docker.internal and the module's port (the DMP
runs in Docker), placed on the table as aas-model's module of that name is: its base where that module's ModuleBase is,
relative to the planar table's TableBase (the line's frame; since 17 Dec against the table's left edge, as the web UI's
Configurator places a module: its back right corner, X towards the table).

The point is that module's too (D81): where the vial is on a shuttle at the module, 30 mm in from the table's edge, its X
at the module. The spec's is where the agents send a shuttle's centre, whose mount they do not know yet.

What each module needs and changes is its type's (aas-model's), which modreg takes it from; how it is called is the generated
module's.

What people do to a module its spec does not say and its type cannot: what it is loaded with and the place of the line it stands
at come from aas-model's module of that name (``held``, plan D84, D85).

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


MIRRORED = ("MaterialLoad", "Installation")     # what a mapping puts into the state store
HELD = (*MIRRORED, "NestPlaces")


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
    said = [v for v in knowledge(ours)["value"] if v["idShort"] in {*stock(), "InstalledAt"}]      # the type's, with what it starts with
    kept = [v for v in knowledge(theirs)["value"] if v["idShort"] not in {s["idShort"] for s in said}]
    knowledge(theirs)["value"] = kept + said
    # A module that uses up a material has these already, with nothing in it (its type's, by modreg).
    env["submodels"] = [s for s in env["submodels"] if s["idShort"] != "Parameters"] + [parameters]
    shell = env["assetAdministrationShells"][0]
    if "Parameters" not in theirs:
        shell["submodels"].append({**shell["submodels"][0], "keys": [{"type": "Submodel", "value": parameters["id"]}]})
    mappings = lambda of: of["AssetInterfacesMappingConfiguration"]["submodelElements"][0]  # noqa: E731
    of_these = lambda m: f'"{parameters["id"]}"' in json.dumps(m)  # noqa: E731
    mirrored = [m for m in mappings(ours)["value"] if of_these(m)]
    if len(mirrored) != sum(e["idShort"] in MIRRORED for e in parameters["submodelElements"]):
        raise ValueError(f"{module.capability}: {len(mirrored)} mappings for {[e['idShort'] for e in parameters['submodelElements']]}")
    mappings(theirs)["value"] = [m for m in mappings(theirs)["value"] if not of_these(m)] + mirrored
    return env


def fixed(env: dict, module: common.Module, given: dict[str, float]) -> dict:
    """``env`` with the parameters of its skill that are no choice of the plan's (a Range would be one) as the values sent."""
    properties = child(capabilities(env)["OfferedCapabilities", module.capability], "PropertySet")
    for name, value in given.items():
        if (held := child(child(properties, name), "Value")) is None:      # it follows from the module's state: the next slot
            continue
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
    if module.robot:
        # A shuttle stands there for the module's process: its place is state, as at the other modules (D36).
        point = spec.points[module.point].model_copy(update={"meaning": "ProcessingPoint"})
        update["points"] = {**spec.points, module.point: point}
    spec = spec.model_copy(update=update)
    target = "pc" if "pc" in spec.targets else next(iter(spec.targets))
    envs = [model.build(p) for p in profiles.describe_all(spec, target, spec_path=common.spec_path(name),
                                                         opcua=f"opc.tcp://{host}:{module.opcua}")]
    env = placed(envs[0], module)
    if module.robot:
        # Which nest, and where the module does not count its slots (the bin's): 0, the robot's program does (the spec's default).
        given = {p: decl.default for p, decl in spec.composites[module.capability].parameters.items()} | (
            {"Nest": module.nest} if module.nest else {})
        env = fixed(env, module, given)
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
