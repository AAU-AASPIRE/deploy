"""Generate the filling module's AASs (the module and its axis, pump and scale) for the simulated module
on this PC: modreg on aseptic-line's spec, OPC UA at host.docker.internal:4840 (the DMP runs in Docker),
placed on the table as aas-model's example module is: its base where that module's ModuleBase is, relative to the
planar table's TableBase (the line's frame; since 17 Dec against the table's left edge, -240, 480, as the web UI's
Configurator places a module: its back right corner, X towards the table).

aseptic-line's execution-model branch still gives the module's points from the middle of its front (Y towards the
table); its main gives them from the back right corner (15 Dec). Until the branch has main's spec, the points are
moved into that frame here as main moved them: (x, y) -> (FLYWAY + y, FLYWAY / 2 - x), Z and the turns as they are.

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

FLYWAY = 240.0   # a module is one flyway wide and deep


def placed(env: dict) -> dict:
    """``env`` with its base where aas-model's example filling module has it, relative to the same coordinate (the
    planar table's TableBase), and its points relative to the base moved from the front's middle into the back right
    corner's frame."""
    from aas_model.resource_instances.modules.filling_module import filling_module
    base = filling_module().variables.Measurements.value["Coordinates"].coordinate["ModuleBase"]
    keys = [k.value for k in base.RelativeTo.value.key]
    value = lambda axis: float(getattr(base, axis).value) if getattr(base, axis, None) is not None else 0.0
    env = place(env, "ModuleBase", (keys[0].removesuffix("/submodels/Variables"), keys[-1]),
                Location(x=value("X"), y=value("Y"), rz=value("Yaw")))
    for name, coordinate in coordinates(env).items():
        parent = next((e for e in coordinate["value"] if e.get("idShort") == "RelativeTo"), None)
        if name == "ModuleBase" or parent is None or parent["value"]["keys"][-1]["value"] != "ModuleBase":
            continue
        x, y = (float(at(coordinate, axis)["value"]) for axis in ("X", "Y"))
        at(coordinate, "X")["value"], at(coordinate, "Y")["value"] = repr(FLYWAY + y), repr(FLYWAY / 2 - x)
    return env


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="folder for the AAS environments (one JSON file each)")
    parser.add_argument("--opcua", default="opc.tcp://host.docker.internal:4840", help="the module's endpoint")
    args = parser.parse_args(argv)
    spec = load(spec_file("filling"))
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
