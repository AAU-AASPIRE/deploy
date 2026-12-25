"""Publish every AAS the lab stack shows, created or replaced: aas-model's lab instances, the example
line, and the modules on their Pis.

    python publish.py                                # to the stack on this PC (http://localhost:8081)
    python publish.py --only aas-model               # one part: aas-model | line | modules | pi-modules | examples (with the Type AASs)
    python publish.py --url http://<server>:8081     # the lab's server: only with the user's go

1. aas-model: the lab's resources as aas-model writes them (``aas_model.resource_instances``,
   ``RESOURCE_FACTORIES``): the modules of the industrial line (loading, stoppering, capping,
   inspection, unloading; the filling module is aas-model's example, ``--only examples``), the planar table and its shuttles, the filling line, the orchestrator and the planner.
2. line: the example line (``cell/examples/example_line.py``) on the lab's table (``--table lab``: 3 x 4
   flyways, the modules where their switch ports are, places.yaml): the line, the planar table and its
   shuttles as the controller describes them, the modules and their components, the products and
   their processes, each process checked. The modules are described for their Pis (``--target pi``),
   so the DMP calls the modules that run; the inspection module, planned only, for the PC.
3. modules: the modules on their Pis that are not on the example line yet (the second stoppering module),
   each with its components, placed on the lab's table where the example line keeps it (north of flyway 0, as
   planar-controller's lab-places has it), so the agents and the Live view know where it works; on the lab
   register.py moves it to the place of the port it is plugged into.

``--robots HOST``: also the robot modules served there (Loading, Unloading, Rejecting: modpy/robots.compose.yaml), each
with its robot and gripper, after aas-model's description of the same modules. For the lab's server as long as the
robots' service has no AASX files: with them the registration publishes the same. Nothing is sent to the robots.

``--only pi-modules`` publishes every module that has a Pi (each spec with a ``pi`` target), each with its
components, described for its Pi, and nothing else: no line, products or planar table.

``--retire-old`` then removes the AASs that are still named as before 21 Dec (``FillingModuleAAS``): with today's
beside them every module would be there twice, for the agents too. They are written to a file first; without the
option they are only listed. Orders and products somebody made on the server stay.

One asset has one AAS, named after it (21 Dec): 1 and 2 describe the same table, shuttles and modules
(``PlanarTable``, ``PlanarShuttle1``, ``StopperingModule``, ...) under the same ids, so the part published
last replaces the other's description. Each gets its picture and its 3D models from the lab's CAD (modreg.cad). BaSyx keeps them in MongoDB: a restart of the stack keeps them.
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
from modreg import cad, model, profile as profiles              # noqa: E402
from modreg.service import AasServer, b64, mapped_last          # noqa: E402

# aas-model's example AASs (examples/aas: the filling module and its components, the vial, its batch, order and
# filling slice), as they are exported there, and the Type AASs they are derived from
# (examples/aas/types, D39), published beside them.
EXAMPLES = Path(__file__).resolve().parents[1] / "aas-model" / "examples" / "aas"

# Modules that run on a Pi and are not on the example line (yet): published alone, from their pi target, each
# with its place round the table (side, flyway from the base corner).
BESIDE_THE_LINE = {SPECS / "stoppering-2.yaml": ("north", 0)}


def aas_model_instances() -> dict[str, dict]:
    """aas-model's lab resources, each as an AAS environment, by idShort."""
    envs = [environment(make()) for make in RESOURCE_FACTORIES.values()]
    return {env["assetAdministrationShells"][0]["idShort"]: env for env in envs}


def environment(resource) -> dict:
    """One of aas-model's resources as an AAS environment."""
    store = build_from_model(resource)
    # The items of a SubmodelElementList carry their idShort in a temporary Property on the way
    # through the conversion; it must not be published (the DMP refuses the mapping that has it).
    strip_temp_id_short_attributes(store)
    return json.loads(json_serialization.object_store_to_json(store))


def modules_beside_the_line() -> dict[str, dict]:
    """The modules not on the example line, each with its components, for their Pis, by idShort."""
    from types import SimpleNamespace
    import example_line
    from modreg.frames import coordinates, place
    from register import places, pose as pose_at
    table, _ = places()
    found = {}
    for path, (side, flyway) in BESIDE_THE_LINE.items():
        spec = load(path)
        pose = pose_at(table, side, flyway)
        where = SimpleNamespace(x=pose["x"], y=pose["y"], z=0.0, rx=0.0, ry=0.0, rz=pose["yaw"])
        for env in (model.build(p) for p in profiles.describe_all(spec, "pi", spec_path=path.relative_to(LINE).as_posix())):
            if "ModuleBase" in coordinates(env):          # the module (not its components): on the table
                env = place(env, "ModuleBase", example_line.table_base(), where)
            found[env["assetAdministrationShells"][0]["idShort"]] = env
    return found


def pi_modules() -> dict[str, dict]:
    """Every module that runs on a Pi, each with its components, for its Pi, by idShort."""
    found = {}
    for path in sorted(SPECS.glob("*.yaml")):
        spec = load(path)
        if "pi" not in spec.targets:
            continue
        for env in (model.build(p) for p in profiles.describe_all(spec, "pi", spec_path=path.relative_to(LINE).as_posix())):
            found[env["assetAdministrationShells"][0]["idShort"]] = env
    return found


def robot_modules(host: str) -> dict[str, dict]:
    """The robot modules, run in Python at ``host``, each with its robot and gripper, by idShort."""
    from modreg import pymodules
    found = {}
    for path in sorted((SPECS / "python").glob("*.yaml")):
        spec = load(path)
        for env in (model.build(p) for p in pymodules.describe_all(spec, next(iter(spec.targets)), f"opc.tcp://{host}:4840",
                                                                    path.relative_to(LINE).as_posix())):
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


def with_its_load(server: AasServer, env: dict) -> dict:
    """``env`` loaded with what the server says it is (Parameters/MaterialLoad, plan D84): somebody loaded the module, and
    publishing it again does not change what it holds. The amount it starts with, should the state store have none
    (MaterialAmount's Initial), is then that load's."""
    found = lambda elements, name: next((e for e in elements or [] if e.get("idShort") == name), None)  # noqa: E731
    parameters = found(env.get("submodels"), "Parameters")
    if found((parameters or {}).get("submodelElements"), "MaterialLoad") is None:
        return env
    held = found((server.get(f"submodels/{b64(parameters['id'])}") or {}).get("submodelElements"), "MaterialLoad")
    if held is None:                                            # not there yet, or as it was before 25 Dec
        return env
    env = json.loads(json.dumps(env))
    for element in found(found(env["submodels"], "Parameters")["submodelElements"], "MaterialLoad")["value"]:
        kept = (found(held["value"], element["idShort"]) or {}).get("value")
        element.pop("value", None)
        if kept is not None:
            element["value"] = kept
    amount = (found(held["value"], "Amount") or {}).get("value")
    knowledge = found((found(env["submodels"], "Variables") or {}).get("submodelElements"), "Knowledge")
    initial = found((found((knowledge or {}).get("value"), "MaterialAmount") or {}).get("value"), "Initial")
    if initial is not None and amount not in (None, ""):
        initial["value"] = amount
    return env


def send(server: AasServer, envs: dict[str, dict]) -> None:
    envs = {name: with_its_load(server, env) for name, env in envs.items()}
    names = {id(env): name for name, env in envs.items()}
    for env in mapped_last(list(envs.values())):
        done = server.publish(*cad.dress(env))
        print(f"{names[id(env)]}: {sum(d.startswith('POST') for d in done)} created, "
              f"{sum(d.startswith('PUT') for d in done)} replaced, "
              f"{sum(d.startswith(('ATTACH', 'THUMBNAIL')) for d in done)} files")


def orders(server: AasServer) -> list[tuple[str, str, str | None]]:
    """The orders on the server: name, status, the product's AAS."""
    from modreg.service import b64
    found = []
    for shell in server.listing("shells"):
        for ref in shell.get("submodels") or [] if shell.get("idShort", "").startswith("Order_") else []:
            sm = server.get(f"submodels/{b64(ref['keys'][-1]['value'])}") or {}
            if sm.get("idShort") == "OrderInformation":
                said = {e["idShort"]: e.get("value") for e in sm["submodelElements"]}
                keys = [k["value"] for v in said.values() if isinstance(v, dict) for k in v.get("keys") or []]
                found.append((said.get("Name") or shell["idShort"], said.get("Status"), next(iter(keys), None)))
    return found


def retire(server: AasServer, remove: bool, folder: Path) -> None:
    """The AASs named as before 21 Dec: listed, or written to a file in ``folder`` and removed with their submodels."""
    from datetime import datetime
    from modreg.service import b64
    from reconcile import Ledger, Reconciler, old_names
    old = old_names(server.listing("shells"))
    if not old:
        return
    print(f"== {len(old)} AASs named as before 21 Dec: {', '.join(sorted(s['idShort'] for s in old))}")
    for order, status, product in orders(server):
        if status in ("Released", "InProduction"):              # the agents start a released order as soon as they run
            print(f"order {order} is {status}" + (f" and names {product}: place it again for today's product"
                                                  if product in {s["id"] for s in old} else ""))
    if not remove:
        print("they are still there: --retire-old removes them")
        return
    submodels = [server.get(f"submodels/{b64(ref['keys'][-1]['value'])}") for s in old for ref in s.get("submodels") or []]
    kept = folder / f"retired-aas-{datetime.now():%Y%m%d-%H%M%S}.json"
    kept.write_text(json.dumps({"assetAdministrationShells": old, "submodels": [s for s in submodels if s]}, ensure_ascii=False),
                    encoding="utf-8")
    line = Reconciler(server, Ledger(None), None)
    for shell in old:
        line.remove_shell(shell)
    print(f"removed; they are in {kept}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://localhost:8081", help="the AAS environment")
    parser.add_argument("--only", choices=["aas-model", "line", "modules", "pi-modules", "examples"], help="publish this part only")
    parser.add_argument("--robots", metavar="HOST", help="also the robot modules, served at this address")
    parser.add_argument("--retire-old", action="store_true", help="remove the AASs named as before 21 Dec, after writing them to a file")
    parser.add_argument("--keep-in", type=Path, default=Path.cwd(), metavar="FOLDER", help="where that file goes (default: here)")
    args = parser.parse_args(argv)
    server = AasServer(args.url, timeout=30)
    if args.only in (None, "aas-model"):
        print("== aas-model's lab instances")
        send(server, aas_model_instances())
    if args.only in (None, "line"):
        print("== the example line, its modules on their Pis")
        import example_line
        with tempfile.TemporaryDirectory() as out:
            example_line.main(["--out", out, "--publish", args.url, "--target", "pi", "--table", "lab"])
    if args.only in (None, "modules"):
        print("== modules beside the line, on their Pis")
        send(server, modules_beside_the_line())
    if args.only == "examples":
        print("== aas-model's example AASs")
        send(server, examples())
    if args.only == "pi-modules":
        print("== every module on its Pi")
        send(server, pi_modules())
    if args.robots:
        print(f"== the robot modules at {args.robots}")
        send(server, robot_modules(args.robots))
    retire(server, args.retire_old, args.keep_in)
    shells = server.listing("shells")
    print(f"{args.url} holds {len(shells)} shells")
    return 0


if __name__ == "__main__":
    sys.exit(main())
