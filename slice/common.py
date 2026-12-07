"""What the slice's scripts share: the workspace beside deploy, the stack's URLs, the generated filling module."""
from __future__ import annotations

import json
from pathlib import Path
import sys

WORKSPACE = Path(__file__).resolve().parents[2]
DEPLOY = WORKSPACE / "deploy"
SIM = WORKSPACE / "aseptic-line" / "cell" / "sim"
EXAMPLES = WORKSPACE / "aas-model" / "examples" / "aas"
for path in (DEPLOY, SIM, WORKSPACE / "pddl-planner"):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

AAS_SERVER = "http://localhost:8081"
AAS_LOOKUP = "http://localhost:8084"
STATE_STORE = "http://localhost:7878"
CONTROLLER = "http://localhost:8090"
SEM = "https://smartproductionlab.aau.dk/semantics/"
PROCESS = "https://smartproductionlab.aau.dk/aas/Vial2mLProcessAAS"


def idshort(env: dict) -> str:
    return env["assetAdministrationShells"][0]["idShort"]


def generated(folder: Path) -> dict[str, dict]:
    """The filling module's AASs that generate_filling.py wrote, by idShort."""
    found = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(folder).glob("*.json"))}
    if not found:
        raise SystemExit(f"{folder} holds no AAS: run generate_filling.py first")
    return found
