"""What the slice's scripts share: the workspace beside deploy, the stack's URLs, the simulated modules."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import NamedTuple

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
PROCESS = "https://smartproductionlab.aau.dk/aas/Vial2mLProcess"


class Module(NamedTuple):
    """A module of aseptic-line simulated on this PC (cell/sim/run_module.py), by its spec's name."""
    capability: str
    point: str                  # of its spec: where the vial stands
    landed: bool                # the shuttle lands for it (D81)
    opcua: int                  # run_module.py --opcua-port
    management: int             # run_module.py --mgmt-port
    example: str                # aas-model's module at the same place (its RESOURCE_FACTORIES), and its point
    example_point: str = "Process"


MODULES = {"filling": Module("Filling", "Fill", True, 4840, 61499, "fillingModule", "Fill"),
           "stoppering": Module("Stoppering", "Press", True, 4841, 61511, "stopperingStation"),
           "capping": Module("Capping", "Crimp", False, 4843, 61512, "cappingStation"),      # 4842 is the planar table's
           "inspection": Module("Inspection", "Inspect", False, 4844, 61513, "inspectionStation")}


def generated(folder: Path) -> dict[str, dict]:
    """The modules' AASs that generate_modules.py wrote, by idShort."""
    found = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(folder).glob("*.json"))}
    if not found:
        raise SystemExit(f"{folder} holds no AAS: run generate_modules.py first")
    return found
