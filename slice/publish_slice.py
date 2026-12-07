"""Publish what the slice needs to the stack on this PC: aas-model's lab instances, aas-model's examples
without its filling module, and the generated filling module in its place.

    python slice/publish_slice.py .cache/filling-aas
    python slice/publish_slice.py .cache/filling-aas --only-filling   # after regenerating the module

A shell that is not on the server yet is first removed from the discovery's lookup: a lookup entry
left from an earlier run makes BaSyx refuse the new shell.
"""
from __future__ import annotations

import argparse
import base64
from pathlib import Path
import urllib.error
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("filling", type=Path, help="the folder generate_filling.py wrote")
    parser.add_argument("--only-filling", action="store_true", help="publish the generated module only")
    parser.add_argument("--url", default=common.AAS_SERVER)
    parser.add_argument("--lookup", default=common.AAS_LOOKUP)
    args = parser.parse_args(argv)
    server = AasServer(args.url, timeout=30)
    if not args.only_filling:
        print("== aas-model's lab instances")
        send(server, P.aas_model_instances(), args.lookup)
        print("== aas-model's examples, without its filling module")
        send(server, {k: v for k, v in P.examples().items() if not k.startswith("Filling")}, args.lookup)
    print("== the generated filling module")
    send(server, common.generated(args.filling), args.lookup)
    print(len(server.listing("shells")), "shells")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
