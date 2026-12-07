"""Generate the filling module's AASs (the module and its axis, pump and scale) for the simulated module
on this PC: modreg on aseptic-line's spec, OPC UA at host.docker.internal:4840 (the DMP runs in Docker),
placed on the table as aas-model's example module is (its base at 240, 720, turned 180 degrees).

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
from modreg.frames import place


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path, help="folder for the AAS environments (one JSON file each)")
    parser.add_argument("--opcua", default="opc.tcp://host.docker.internal:4840", help="the module's endpoint")
    args = parser.parse_args(argv)
    spec = load(spec_file("filling"))
    envs = [model.build(p) for p in profiles.describe_all(spec, "pc", spec_path="cell/modules/filling.yaml",
                                                         opcua=args.opcua)]
    envs[0] = place(envs[0], "ModuleBase", None, Location(x=240.0, y=720.0, rz=180.0))
    args.out.mkdir(parents=True, exist_ok=True)
    for env in envs:
        aas = env["assetAdministrationShells"][0]
        (args.out / f"{aas['idShort']}.json").write_text(json.dumps(env, indent=1), encoding="utf-8")
        print(aas["idShort"], aas["id"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
