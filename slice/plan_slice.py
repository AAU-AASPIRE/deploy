"""Plan the slice for one vial from the live state store and publish the Process AAS the controller runs:
the example line's AASs (the generated filling module in place of the example's, the planar table,
shuttle 1 and the unloading station), the store's snapshot with the unit held by shuttle 1, ENHSP's plan, pddl-planner's tree
(`tree.py`) and its Policy Blob in Vial2mLProcess, and beside it the plan as the process graph (`export.py`: the
ProcessStructure and Bindings, occupying and releasing as leaves). The controller runs the Policy until phase 15 step 7 has it run the
graph.

    python slice/plan_slice.py .cache/filling-aas                    # plan, tree, publish
    python slice/plan_slice.py .cache/filling-aas --tree tree.xml    # also write the tree
    python slice/plan_slice.py .cache/filling-aas --plan-only        # print the plan and its losses
    python slice/plan_slice.py .cache/filling-aas --problem          # print the PDDL problem
    python slice/plan_slice.py .cache/filling-aas --fond             # the graph from PR2's FOND policy (outcomes as
                                                                     # guarded edges); the Policy Blob stays ENHSP's
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import common
from aas_model.id_injector import inject_ids
from aas_model.resource_instances.nests import good_nest, reject_nest
from aas_model.resource_instances.systems.planar_table import planar_table
from aas_model.resource_instances.stations.unloading_station import unloading_station
from aas_model.resource_instances.transport.planar_shuttle import planar_shuttle_1
from modplan.execution import read
from modreg import model
from pddl_planner.execution.policy import attach, policy
from pddl_planner.execution.export import export, export_policy, solve_plan
from pddl_planner.execution.problem import FOND, compile_problem, solve_policy, step_of
from pddl_planner.execution.snapshot import http_select, snapshot
from pddl_planner.execution.tree import tree


def built(aas):
    inject_ids(aas)
    return model.environment(aas)


def line(filling: Path) -> list[dict]:
    """The slice's AAS environments: aas-model's examples with the generated module, the table, shuttle 1, the
    unloading station and its nests (where a unit leaves the line, so a shuttle it occupied can be released, D57)."""
    gen = common.generated(filling)
    envs = [gen.get(p.stem) or json.loads(p.read_text(encoding="utf-8")) for p in sorted(common.EXAMPLES.glob("*.json"))
            if "OpenTime" not in p.name and "Stoppering" not in p.name]
    return envs + [built(a) for a in (planar_table(), planar_shuttle_1(), unloading_station(), good_nest(), reject_nest())]


def process_aas(t, c, up_plan, envs, r, fond=None) -> dict:
    """The Process AAS: the Policy with the tree, and the plan as the process graph (or, given `fond`, the FOND problem
    compiled from the same state, PR2's policy as the graph)."""
    pid = common.PROCESS
    shell = {"modelType": "AssetAdministrationShell", "id": pid, "idShort": pid.rsplit("/", 1)[-1],
             "assetInformation": {"assetKind": "Instance", "globalAssetId": pid + "/asset"}, "submodels": []}
    process = attach({"assetAdministrationShells": [shell], "submodels": [], "conceptDescriptions": []},
                     policy(pid, t, c, "enhsp"))
    exported = export_policy(fond, solve_policy(fond), envs, r, process) if fond else export(c, up_plan, envs, r, process)
    print("GRAPH", sorted(exported.graph.processes), "FINDINGS", [f"{f.code} {f.path}" for f in exported.findings])
    return exported.environment


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("filling", type=Path, help="the folder generate_filling.py wrote")
    parser.add_argument("--tree", type=Path, help="write the tree's XML here")
    parser.add_argument("--plan-only", action="store_true", help="plan, print, publish nothing")
    parser.add_argument("--problem", action="store_true", help="print the PDDL problem and stop")
    parser.add_argument("--fond", action="store_true", help="publish the graph of PR2's FOND policy")
    parser.add_argument("--store", default=common.STATE_STORE)
    parser.add_argument("--url", default=common.AAS_SERVER)
    args = parser.parse_args(argv)

    envs = line(args.filling)
    print([common.idshort(e) for e in envs])
    merged = {k: [x for e in envs for x in e.get(k, [])]
              for k in ("assetAdministrationShells", "submodels", "conceptDescriptions")}
    r = read(merged)
    product = next(e for e in envs if common.idshort(e) == "Vial2mL")
    shuttle = next(e for e in envs if common.idshort(e) == "PlanarShuttle1")["assetAdministrationShells"][0]["id"]
    init = snapshot(http_select(f"{args.store}/query"), envs)
    print("SNAPSHOT", init)
    # The unit is admitted on shuttle 1 (D35); nothing in the store says so before admission.
    init[("{unit}", common.SEM + "HeldBy")] = shuttle
    c = compile_problem(r, envs, product, init)
    if args.problem:
        print(c.problem)
        return 0
    up_plan = solve_plan(c)
    plan = [step_of(c, a) for a in up_plan.actions]
    print("PLAN", [(s.capability.path.rsplit("/", 1)[-1], s.bound) for s in plan])
    print("LOSSES", len(c.losses))
    for loss in c.losses:
        print("  ", loss)
    if args.plan_only:
        return 0
    t = tree(c, plan, envs, product, r)
    if args.tree:
        args.tree.write_text(t.text(), encoding="utf-8")
    print("UNWRITTEN", t.unwritten)
    import publish as P
    from modreg.service import AasServer
    fond = compile_problem(r, envs, product, init, formalism=FOND) if args.fond else None
    P.send(AasServer(args.url, timeout=30), {"Vial2mLProcess": process_aas(t, c, up_plan, envs, r, fond)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
