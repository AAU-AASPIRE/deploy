"""Generate the AASs of the modules simulated on this PC (common.MODULES: filling, stoppering, capping, inspection; each the
module and its components): modreg on aseptic-line's specs, OPC UA at host.docker.internal and the module's port (the DMP
runs in Docker), placed on the table as aas-model's module of that name is: its base where that module's ModuleBase is,
relative to the planar table's TableBase (the line's frame; since 17 Dec against the table's left edge, as the web UI's
Configurator places a module: its back right corner, X towards the table).

The point is that module's too (D81): where the vial is on a shuttle at the station, 30 mm in from the table's edge, its X
at the station. The spec's is where the agents send a shuttle's centre, whose mount they do not know yet.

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


def placed(env: dict, module: common.Module) -> dict:
    """``env`` with its base where aas-model's module of that name has it, relative to the same coordinate (the planar
    table's TableBase), and its point where that module has its own."""
    from aas_model.resource_instances import RESOURCE_FACTORIES
    from aas_model.resource_instances.modules.filling_module import filling_module
    make = {**RESOURCE_FACTORIES, "fillingModule": filling_module}[module.example]
    example = make().variables.Measurements.value["Coordinates"].coordinate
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


def generate(name: str, host: str) -> list[dict]:
    """The AAS environments of a module, the module's first."""
    module = common.MODULES[name]
    spec = load(spec_file(name))
    # Landed on its scale or under its press (D81). Stated here, not in the spec, until the agents land a shuttle too.
    capability = spec.capabilities[module.capability].model_copy(update={"at": module.point, "landed": module.landed})
    spec = spec.model_copy(update={"capabilities": {**spec.capabilities, module.capability: capability}})
    envs = [model.build(p) for p in profiles.describe_all(spec, "pc", spec_path=f"cell/modules/{name}.yaml",
                                                         opcua=f"opc.tcp://{host}:{module.opcua}")]
    return [placed(envs[0], module), *envs[1:]]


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
