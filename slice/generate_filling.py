"""Generate the filling module's AASs (the module and its axis, pump and scale) for the simulated module
on this PC: modreg on aseptic-line's spec, OPC UA at host.docker.internal:4840 (the DMP runs in Docker),
placed on the table as aas-model's example module is: its base where that module's ModuleBase is, relative to the
planar table's TableBase (the line's frame; since 17 Dec against the table's left edge, -240, 480, as the web UI's
Configurator places a module: its back right corner, X towards the table).

The point is that module's too (D81): where the vial is on a shuttle at the station, 30 mm in from the table's edge, its X
at the station. The spec's is where the agents send a shuttle's centre, whose mount they do not know yet.

    python slice/generate_filling.py .cache/filling-aas
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import common  # noqa: F401  (paths)
from modgen import load, spec_file
from modgen.spec import Location
from modreg import model, profile as profiles
from modreg.frames import at, coordinates, place


def placed(env: dict) -> dict:
    """``env`` with its base where aas-model's example filling module has it, relative to the same coordinate (the
    planar table's TableBase), and its Fill point where that module has its own."""
    from aas_model.resource_instances.modules.filling_module import filling_module
    example = filling_module().variables.Measurements.value["Coordinates"].coordinate
    base = example["ModuleBase"]
    keys = [k.value for k in base.RelativeTo.value.key]
    value = lambda axis: float(getattr(base, axis).value) if getattr(base, axis, None) is not None else 0.0
    env = place(env, "ModuleBase", (keys[0].removesuffix("/submodels/Variables"), keys[-1]),
                Location(x=value("X"), y=value("Y"), rz=value("Yaw")))
    found = coordinates(env)
    for axis in ("X", "Y", "Yaw"):
        at(found["Fill"], axis)["value"] = getattr(example["Fill"], axis).value
        if axis != "Yaw":                     # the needle is above the vial
            at(found["LinearAxisOrigin"], axis)["value"] = getattr(example["Fill"], axis).value
    return env


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="folder for the AAS environments (one JSON file each)")
    parser.add_argument("--opcua", default="opc.tcp://host.docker.internal:4840", help="the module's endpoint")
    args = parser.parse_args(argv)
    spec = load(spec_file("filling"))
    # On the scale (D81). Stated here, not in the spec, until the agents land a shuttle too.
    filling = spec.capabilities["Filling"].model_copy(update={"landed": True})
    spec = spec.model_copy(update={"capabilities": {**spec.capabilities, "Filling": filling}})
    envs = [model.build(p) for p in profiles.describe_all(spec, "pc", spec_path="cell/modules/filling.yaml",
                                                         opcua=args.opcua)]
    envs[0] = placed(envs[0])
    args.out.mkdir(parents=True, exist_ok=True)
    for env in envs:
        aas = env["assetAdministrationShells"][0]
        (args.out / f"{aas['idShort']}.json").write_text(json.dumps(env, indent=1), encoding="utf-8")
        print(aas["idShort"], aas["id"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
