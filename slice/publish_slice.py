"""Publish what the slice needs to the stack on this PC: aas-model's lab instances and examples without the modules
generated for the simulated ones, and those in their place.

    python slice/publish_slice.py .cache/modules-aas
    python slice/publish_slice.py .cache/modules-aas --only-generated   # after regenerating the modules

A shell that is not on the server yet is first removed from the discovery's lookup: a lookup entry
left from an earlier run makes BaSyx refuse the new shell. Then the resources' asserted Initials go into the state store
where it has no value yet (modplan.execution.seed): where each nest is mounted and what it is for (D57), what is left in a module;
``--store ''`` skips that.
"""
from __future__ import annotations

import argparse
import base64
from pathlib import Path
import urllib.error
import urllib.parse
import urllib.request

import common
import publish as P
from modreg.service import AasServer


def b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def send(server: AasServer, envs: dict[str, dict], lookup: str) -> None:
    have = {s["id"] for s in server.listing("shells")}
    for env in envs.values():
        for shell in env.get("assetAdministrationShells", []):
            if shell["id"] not in have:
                try:
                    urllib.request.urlopen(urllib.request.Request(f"{lookup}/lookup/shells/{b64(shell['id'])}",
                                                                  method="DELETE"))
                    print("unlinked", shell["id"])
                except urllib.error.URLError:
                    pass
    P.send(server, envs)


def seed(server: AasServer, store: str) -> None:
    """The resources' asserted Initials on the server, into the store where it has none (modplan.execution.seed)."""
    from modorder.planning import line_environments, merged
    from modplan.execution import read
    from modplan.execution.seed import seed_updates
    envs = line_environments(server)
    types = {shell["id"] for env in envs for shell in env.get("assetAdministrationShells", [])
             if (shell.get("assetInformation") or {}).get("assetKind") == "Type"}
    updates = seed_updates(read(merged(envs)), writer="publish_slice", skip=types)
    for update in updates:
        urllib.request.urlopen(urllib.request.Request(f"{store}/update",
                                                      data=urllib.parse.urlencode({"update": update}).encode()),
                               timeout=30)
    print(len(updates), "asserted resource variables seeded where the store had none")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("modules", type=Path, help="the folder generate_modules.py wrote")
    parser.add_argument("--only-generated", action="store_true", help="publish the generated modules only")
    parser.add_argument("--url", default=common.AAS_SERVER)
    parser.add_argument("--lookup", default=common.AAS_LOOKUP)
    parser.add_argument("--store", default=common.STATE_STORE, help="the state store to seed ('': none)")
    args = parser.parse_args(argv)
    server = AasServer(args.url, timeout=30)
    generated = common.generated(args.modules)
    if not args.only_generated:
        print("== aas-model's lab instances, without the generated modules")
        send(server, {k: v for k, v in P.aas_model_instances().items() if k not in generated}, args.lookup)
        print("== the product's parts, and a lot of each")
        send(server, P.parts_and_lots(), args.lookup)
        print("== aas-model's examples, without its filling module")
        send(server, {k: v for k, v in P.examples().items() if not k.startswith("Filling") or k.endswith("Type")}, args.lookup)
    print("== the generated modules")
    send(server, generated, args.lookup)
    print(len(server.listing("shells")), "shells")
    if args.store:
        seed(server, args.store)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
