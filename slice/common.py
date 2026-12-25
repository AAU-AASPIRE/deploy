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
    """A module of aseptic-line simulated on this PC, by its spec's name: in FORTE (cell/sim/run_module.py), or in Python
    where its spec is one of cell/modules/python (python -m modpy serve)."""
    capability: str
    point: str                  # of its spec: where the vial stands
    landed: bool                # the shuttle lands for it (D81)
    opcua: int                  # run_module.py --opcua-port
    management: int | None      # run_module.py --mgmt-port; None: run by modpy
    example: str                # aas-model's module at the same place (its RESOURCE_FACTORIES), and its point
    example_point: str = "Process"
    type: str | None = None     # its Type AAS, where the spec names none
    described: bool = False     # what it does is described as aas-model's module does it (a robot's: from nest to shuttle)
    stock: bool = False         # it uses up a material: what it holds and takes of it is described as aas-model's module does it


MODULES = {"filling": Module("Filling", "Fill", True, 4840, 61499, "fillingModule", "Fill", stock=True),
           "stoppering": Module("Stoppering", "Press", True, 4841, 61511, "stopperingModule", stock=True),
           "capping": Module("Capping", "Crimp", False, 4843, 61512, "cappingModule", stock=True),      # 4842 is the planar table's
           "inspection": Module("Inspection", "Inspect", False, 4844, 61513, "inspectionModule"),
           # The robots' modules: one modpy serves the three.
           "loading": Module("Loading", "Place", False, 4845, None, "loadingModule", type="LoadingModule", described=True),
           "unloading": Module("Unloading", "Pick", False, 4845, None, "unloadingModule", type="UnloadingModule", described=True),
           "rejecting": Module("Rejecting", "Pick", False, 4845, None, "rejectingModule", type="RejectingModule", described=True)}


def spec_path(name: str) -> str:
    """A module's spec, from aseptic-line."""
    from modgen import spec_file
    return spec_file(name).relative_to(WORKSPACE / "aseptic-line").as_posix()


def generated(folder: Path) -> dict[str, dict]:
    """The modules' AASs that generate_modules.py wrote, by idShort."""
    found = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(folder).glob("*.json"))}
    if not found:
        raise SystemExit(f"{folder} holds no AAS: run generate_modules.py first")
    return found
