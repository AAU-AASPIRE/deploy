"""Offline tests of the lab stack's script (deploy/aas.py)."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import aas  # noqa: E402


def test_the_behaviour_tree_is_in_charge_where_only_its_order_manager_is_started_and_nobody_said_otherwise(monkeypatch):
    monkeypatch.delenv("LINE_ORCHESTRATOR", raising=False)
    assert aas.in_charge(agents=False, orders=True, lines=[]) == "bt"
    assert aas.in_charge(agents=True, orders=True, lines=[]) is None                          # the compose file's: mas
    assert aas.in_charge(agents=False, orders=False, lines=[]) is None
    assert aas.in_charge(agents=False, orders=True, lines=["LINE_ORCHESTRATOR=mas"]) is None
    monkeypatch.setenv("LINE_ORCHESTRATOR", "mas")
    assert aas.in_charge(agents=False, orders=True, lines=[]) is None
