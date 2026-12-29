"""An AASX file of each of the line's assets, with everything it is made of: its AAS and those of all its parts, their pictures and
their CAD (GLB to look at, STEP to work with, STL to print).

    python packages.py --out <folder>                      # every one
    python packages.py --out <folder> Filling PlanarTable  # some, by name
    python packages.py --out <folder> --robots <host>      # the robot modules described as served there

One file per module (Filling, both Stoppering, Capping, Inspection, Loading, Unloading, Rejecting), as the registration and a
module's own Pi (``pi.py aas``) have them, a robot's with its nest or its box for rejects besides, one of the planar table with its shuttles, and one of the line, which holds its own AAS
and picture and names its modules: each of those has its file. Every file is read back and checked: its bills of materials against IDTA 02011 (``modreg.bom``), and
that no file it names is missing. What the registration service's own check (ARSO, the vocabulary) finds is said beside it: the
robots' signals have no vocabulary yet, and aas-model's table and line are not described as ARSO has them.

The files hold the lab's CAD, with the manufacturers' models: they are not for a public repository.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import sys

import publish

ONTOLOGY = Path(__file__).resolve().parents[1] / "ontologies" / "ARSO"
LINE, TABLE = "AAUFillingLine", "PlanarTable"
BESIDE = {"Loading": ["InputNest"], "Unloading": ["GoodNest"], "Rejecting": ["RejectBin"]}       # aas-model's: what stands beside a robot


def assets() -> dict[str, Path | None]:
    """The assets there is a file of: a module by its spec, the table and the line by none."""
    specs = [path for path, _ in publish.on_pis()] + [path for path in sorted((publish.SPECS / "python").glob("*.yaml")) if "lab" in publish.load(path).targets]
    return {publish.load(path).opcua_root.rstrip("/").rsplit("/", 1)[-1]: path for path in specs} | {TABLE: None, LINE: None}


def described(name: str, spec: Path | None, robots: str) -> list[dict]:
    """The AAS of an asset and those its description has."""
    if spec is None:
        lab = publish.aas_model_instances()
        return [lab[name], *(env for other, env in lab.items() if name == TABLE and other.startswith("PlanarShuttle"))]
    module, where = publish.load(spec), spec.relative_to(publish.LINE).as_posix()
    if "lab" in module.targets:
        found = publish.pymodules.describe_all(module, next(iter(module.targets)), f"opc.tcp://{robots}:4840", where)
    else:
        by = publish.pymodules if publish.pymodules.runs_in_python(spec) else publish.profiles
        found = by.describe_all(module, "pi", spec_path=where)
    lab = publish.aas_model_instances() if name in BESIDE else {}
    return [*(publish.model.build(profile) for profile in found), *(lab[other] for other in BESIDE.get(name, ()))]


def pack(name: str, spec: Path | None, robots: str, out: Path) -> tuple[str, int, list[str], list[str]]:
    """The file of one asset written to ``out``: how many AASs it holds, what is wrong with it, and what the registration's check finds."""
    import warnings
    from modreg import aasx, bom
    from modreg.ontology import Blueprint
    from modreg.service import Refused, Registry
    warnings.filterwarnings("ignore", module="pydantic")
    data = aasx.packed(bom.complete(described(name, spec, robots)), name)
    (out / f"{name}.aasx").write_bytes(data)
    package = aasx.read(data)
    held, found, registry = package.shells(), [], Registry(out / ".checked", Blueprint(ONTOLOGY))
    named = {e["value"] for env in held for s in env["submodels"] for e in files(s) if str(e.get("value", "")).startswith("/aasx/")}
    for env in held:
        try:
            registry.checked(env, "", "")
        except Refused as error:
            found += [f"{env['assetAdministrationShells'][0]['idShort']}: {reason}" for reason in error.reasons]
    return f"{name}.aasx ({len(data) / 1e6:.1f} MB)", len(held), [*bom.problems(held), *(f"the file {f} is not in it" for f in sorted(named - set(package.files)))], found


def files(element: dict):
    """The File elements in an element or submodel."""
    if element.get("modelType") == "File":
        yield element
    value = element.get("value")
    for child in [*(element.get("submodelElements") or []), *(value if isinstance(value, list) else []), *(element.get("statements") or [])]:
        if isinstance(child, dict):
            yield from files(child)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("assets", nargs="*", help="only these (Filling, PlanarTable, ...)")
    parser.add_argument("--out", type=Path, required=True, help="the folder the files are written to")
    parser.add_argument("--robots", metavar="HOST", default="172.20.100.172", help="where the robot modules are served (default: the lab's server)")
    args = parser.parse_args(argv)
    found = assets()
    if unknown := set(args.assets) - set(found):
        parser.error(f"no asset {', '.join(sorted(unknown))}; there are {', '.join(found)}")
    args.out.mkdir(parents=True, exist_ok=True)
    wrong = 0
    with ProcessPoolExecutor(4) as pool:
        jobs = [pool.submit(pack, name, spec, args.robots, args.out) for name, spec in found.items() if not args.assets or name in args.assets]
        for job in jobs:
            name, count, problems, found = job.result()
            wrong += bool(problems)
            print(f"{name}: {count} AASs, " + ("WRONG" if problems else "its bills of materials and files are right")
                  + "".join(f"\n  {p}" for p in problems)
                  + (f"\n  the registration's check finds {len(found)}: {found[0]}" + (" ..." if len(found) > 1 else "") if found else ""), flush=True)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
