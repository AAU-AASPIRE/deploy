"""Publish every AAS the lab stack shows, created or replaced: aas-model's lab instances, the example
line, and the modules on their Pis.

    python publish.py                                # to the stack on this PC (http://localhost:8081)
    python publish.py --only aas-model               # one part: aas-model | line | modules | examples (with the Type AASs)
    python publish.py --url http://<server>:8081     # the lab's server: only with the user's go

1. aas-model: the lab's resources as aas-model writes them (``aas_model.resource_instances``,
   ``RESOURCE_FACTORIES``): the modules of the industrial line (loading, stoppering, capping,
   inspection, unloading; the filling module is aas-model's example, ``--only examples``), the planar table and its shuttles, the filling line, the orchestrator and the planner.
2. line: the example line (``cell/examples/example_line.py``): the line, the planar table and its
   shuttles as the controller describes them, the modules and their components, the products and
   their processes, each process checked. The modules are described for their Pis (``--target pi``),
   so the DMP calls the modules that run; the inspection module, planned only, for the PC.
3. modules: the modules on their Pis that are not on the example line yet (the second filling module),
   each with its components.

One asset has one AAS, named after it (21 Dec): 1 and 2 describe the same table, shuttles and modules
(``PlanarTable``, ``PlanarShuttle1``, ``StopperingModule``, ...) under the same ids, so the part published
last replaces the other's description. BaSyx keeps them in MongoDB: a restart of the stack keeps them.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile

LINE = Path(__file__).resolve().parents[1] / "aseptic-line"      # beside this repository
sys.path.insert(0, str(LINE / "cell" / "examples"))

from basyx.aas.adapter.json import json_serialization          # noqa: E402

try:                                                            # aas-model before the merge of 26 Nov
    from aas_pydantic.convert_util import strip_temp_id_short_attributes   # noqa: E402
except ImportError:                                             # the merged aas-model needs no stripping
    def strip_temp_id_short_attributes(store):                  # noqa: E302
        return store

from aas_model.builder import build_from_model                 # noqa: E402
from aas_model.resource_instances import RESOURCE_FACTORIES     # noqa: E402
from modgen import SPECS, load                                  # noqa: E402
from modreg import model, profile as profiles                   # noqa: E402
from modreg.service import AasServer, mapped_last               # noqa: E402

# aas-model's example AASs (examples/aas: the filling module and its components, the vial and its batch, the open-time
# example of the execution model's draft 2), as they are exported there, and the Type AASs they are derived from
# (examples/aas/types, D39), published beside them.
EXAMPLES = Path(__file__).resolve().parents[1] / "aas-model" / "examples" / "aas"

# Modules that run on a Pi and are not on the example line (yet): published alone, from their pi target.
BESIDE_THE_LINE = [SPECS / "filling-2.yaml"]


def aas_model_instances() -> dict[str, dict]:
    """aas-model's lab resources, each as an AAS environment, by idShort."""
    found = {}
    for make in RESOURCE_FACTORIES.values():
        store = build_from_model(make())
        # The items of a SubmodelElementList carry their idShort in a temporary Property on the way
        # through the conversion; it must not be published (the DMP refuses the mapping that has it).
        strip_temp_id_short_attributes(store)
        env = json.loads(json_serialization.object_store_to_json(store))
        found[env["assetAdministrationShells"][0]["idShort"]] = env
    return found


def modules_beside_the_line() -> dict[str, dict]:
    """The modules not on the example line, each with its components, for their Pis, by idShort."""
    found = {}
    for path in BESIDE_THE_LINE:
        spec = load(path)
        for env in (model.build(p) for p in profiles.describe_all(spec, "pi", spec_path=path.relative_to(LINE).as_posix())):
            found[env["assetAdministrationShells"][0]["idShort"]] = env
    return found


def derived(env: dict) -> str | None:
    """The id of the Type AAS ``env``'s shell is derived from."""
    keys = (env["assetAdministrationShells"][0].get("derivedFrom") or {}).get("keys") or [{}]
    return keys[0].get("value")


def examples() -> dict[str, dict]:
    """aas-model's example AASs and the Type AASs an AAS is derived from (an example or one of aas-model's lab
    instances), each file an AAS environment, by idShort (the types first). The types above them (Resource, Module,
    System, ...) stay in aas-model: every tool reads the type tree from aas_model.types, none from the server."""
    def load(path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8"))
    found = {env["assetAdministrationShells"][0]["idShort"]: env for env in map(load, sorted(EXAMPLES.glob("*.json")))}
    used = {derived(env) for env in [*found.values(), *aas_model_instances().values()]}
    types = {env["assetAdministrationShells"][0]["idShort"]: env for env in map(load, sorted((EXAMPLES / "types").glob("*.json")))
             if env["assetAdministrationShells"][0]["id"] in used}
    return {**types, **found}


def send(server: AasServer, envs: dict[str, dict]) -> None:
    names = {id(env): name for name, env in envs.items()}
    for env in mapped_last(list(envs.values())):
        done = server.publish(env)
        print(f"{names[id(env)]}: {sum(d.startswith('POST') for d in done)} created, "
              f"{sum(d.startswith('PUT') for d in done)} replaced")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:8081", help="the AAS environment")
    parser.add_argument("--only", choices=["aas-model", "line", "modules", "examples"], help="publish this part only")
    args = parser.parse_args(argv)
    server = AasServer(args.url, timeout=30)
    if args.only in (None, "aas-model"):
        print("== aas-model's lab instances")
        send(server, aas_model_instances())
    if args.only in (None, "line"):
        print("== the example line, its modules on their Pis")
        import example_line
        with tempfile.TemporaryDirectory() as out:
            example_line.main(["--out", out, "--publish", args.url, "--target", "pi"])
    if args.only in (None, "modules"):
        print("== modules beside the line, on their Pis")
        send(server, modules_beside_the_line())
    if args.only == "examples":
        print("== aas-model's example AASs")
        send(server, examples())
    shells = server.listing("shells")
    print(f"{args.url} holds {len(shells)} shells")
    return 0


if __name__ == "__main__":
    sys.exit(main())
