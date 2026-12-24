"""ready.py: is the line ready for a run, judged on answers as the lab's parts give them."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ready                                                                       # noqa: E402
from ready import LEFT_OUT, OK, TODO                                               # noqa: E402


def health(**changed) -> dict:
    module = {"name": "Filling", "state": "Execute", "occupied": False, "homed": {"LinearAxis": True},
              "skills": {"Home": "Idle", "MoveAxis": "Idle", "Filling": "Idle"}, **changed.pop("module", {})}
    return {"status": "ok", "problems": [], "module": module, **changed}


def test_a_module_is_ready_when_it_is_homed_free_and_has_the_skills_its_aas_describes():
    assert ready.module("Filling", health(), ["Filling"])[1] == OK
    for wrong, said in (({"state": "Stopped"}, "is Stopped"), ({"homed": {"LinearAxis": False}}, "not homed: LinearAxis"),
                        ({"occupied": True}, "still occupied"), ({"skills": {"Filling": "Failed"}}, "not idle: Filling")):
        _, how, text = ready.module("Filling", health(module=wrong), ["Filling"])
        assert how == TODO and said in text
    assert "does not answer" in ready.module("Filling", None, ["Filling"])[2]
    assert "no AAS" in ready.module("Filling", health(), None)[2]
    assert ready.module("Loading", health(problems=["Robot: no answer"], module={"state": "Stopped"}), ["Filling"])[2] == "Robot: no answer"


def test_a_program_older_than_its_aas_is_told():
    """The lab's filling module on 24 Dec: its program called the skill Dispensing, its AAS and the agents Filling."""
    _, how, text = ready.module("Filling", health(module={"skills": {"Dispensing": "Idle"}}), ["Filling"])
    assert how == TODO and "no Filling" in text and "pi.py module" in text


def test_the_skills_the_program_has_are_those_the_aas_says_are_built():
    said = lambda name, how: {"idShort": name, "value": [{"idShort": "Deployment", "value": how}]}        # noqa: E731
    skills = {"submodelElements": [said("Filling", "Built"), said("DoubleDose", "Described"), {"idShort": "Reset", "value": []},
                                   {"idShort": "Note", "value": "x"}]}
    assert ready.built_skills(skills) == ["Filling"] and ready.built_skills(None) == []


def test_an_order_that_is_open_is_to_be_closed():
    assert ready.orders([("a", "Completed", True), ("b", "Failed", False)]) == ("Orders", OK, "none open (2 on the server)")
    _, how, text = ready.orders([("vial3", "Released", False), ("a", "Interrupted", True)])
    assert how == TODO and "vial3 is Released and names a product that is not on the server" in text and "a is Interrupted" in text


def test_the_dmp_is_ready_when_every_mapping_is_live():
    good = {"state": "ready", "ready": True, "converged": True, "installedMappings": 495, "failedMappings": 0}
    assert ready.dmp(good) == ("DMP", OK, "495 mappings live")
    assert ready.dmp({**good, "failedMappings": 2})[1:] == (TODO, "ready, 495 mappings live, 2 failed")
    assert ready.dmp(None)[1] == TODO


def view(**changed) -> dict:
    machines = [{"agent": "fillingmodule", "state": "Execute", "stock": {"Doses": {"capacity": 20, "level": 20}}},
                {"agent": "unloading", "state": "Execute", "stock": {"Finished": {"capacity": 12, "level": 0, "collect": True}}},
                {"agent": "transport", "state": "Execute", "shuttles": 3, "out": [], "units": {}}]
    return {"state": "Execute", "mode": "Production", "orchestrator": "mas", "machines": machines, **changed}


def test_a_line_after_a_reset_is_ready():
    assert {how for _, how, _ in ready.line(view(), ["Filling", "Unloading"], False)} == {OK}


def test_what_a_run_left_behind_is_to_do():
    after = view(state="Stopped")
    after["machines"][0].update(stock={"Doses": {"capacity": 20, "level": 8}}, waits_for_reset=True)
    after["machines"][1]["stock"]["Finished"]["level"] = 12
    after["machines"][2].update(out=[2], units={"Vial2mL#7": 1})
    rows = {part: text for part, how, text in ready.line(after, ["Filling", "Unloading", "Capping"], False) if how == TODO}
    assert set(rows) == {"Line", "Agents", "Stock", "Taken out", "Waits for a reset", "Shuttles"}
    assert rows["Stock"] == "fillingmodule: refill Doses (8 of 20); unloading: empty Finished (12 of 12)"
    assert rows["Agents"] == "none runs for Capping" and rows["Shuttles"].endswith("Vial2mL#7 on 1") and "shuttle 2" in rows["Taken out"]


def test_before_the_agents_start_that_they_do_not_run_is_right():
    assert ready.line(None, [], True) == [("Agents", OK, "do not run yet")]
    assert ready.line(None, [], False)[0][1] == TODO and ready.line(view(), [], True)[0] == ("Agents", TODO, "run already")


def test_it_waits_until_all_is_well_and_says_how_long_that_took(monkeypatch, capsys):
    looks = [[("Orders", TODO, "a is Released")], [("Orders", TODO, "a is Released")], [("Orders", OK, "none open"), ("Loading module", LEFT_OUT, "")]]
    monkeypatch.setattr(ready, "look", lambda *_: looks.pop(0))
    monkeypatch.setattr(ready.time, "sleep", lambda _: None)
    assert ready.main(["--wait"]) == 0
    said = capsys.readouterr().out
    assert said.count("a is Released") == 1 and "\nReady\n" in said and "after 0.0 min" in said
    monkeypatch.setattr(ready, "look", lambda *_: [("Orders", TODO, "a is Released")])
    assert ready.main([]) == 1
