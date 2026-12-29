"""robotrun.py against a robot whose variables behave as its program answers them (AaspireVars' contract)."""
from __future__ import annotations

import pytest

import robotrun
from modpy.c3bridge import C3Error


class Robot:
    """KUKA4 with AaspireOutfeed waiting for a job; ``error``: what it answers instead of done."""

    def __init__(self, error=0, **more):
        self.error, self.jobs, self.log = error, [], []
        self.v = {"$MODE_OP": "#T1", "$PRO_NAME1[]": '"AASPIREOUTFEED"', "$PRO_STATE1": "#P_ACTIVE", "AAS_READY": "TRUE", "AAS_START": "FALSE", "AAS_JOB": "0",
                  "AAS_DONE": "FALSE", "AAS_ERROR": "FALSE", "AAS_ERROR_CODE": "0", "$OV_PRO": "100", "AAS_OFFSET_Z": "0.0", **more}
        for n in range(1, 9):
            self.v[f"TOOL_DATA[{n}]"] = self.v[f"BASE_DATA[{n}]"] = "{FRAME: X 0.0, Y 0.0, Z 0.0, A 0.0, B 0.0, C 0.0}"

    def read(self, name):
        if name not in self.v:
            raise C3Error(name)
        return self.v[name]

    def write(self, name, value):
        self.log.append(name)
        self.v[name] = value
        if name == "AAS_START" and value == "TRUE":
            self.jobs.append({k: self.v.get(k) for k in ("AAS_JOB", "AAS_SLOT", "AAS_OFFSET_Z")})
            self.v.update({"AAS_ERROR": "TRUE", "AAS_ERROR_CODE": str(self.error)} if self.error else {"AAS_DONE": "TRUE"})
        elif name == "AAS_START":
            self.v.update(AAS_DONE="FALSE", AAS_ERROR="FALSE", AAS_READY="TRUE")

    def close(self):
        pass


@pytest.fixture
def run(monkeypatch):
    sent = []
    monkeypatch.setattr(robotrun, "TcpLink", lambda *a, **k: type("Link", (), {"close": lambda self: None})())
    monkeypatch.setattr(robotrun, "send", lambda link, key, text, timeout: (sent.append(text), (0.01, ["OK"]))[1])
    monkeypatch.setattr(robotrun.time, "sleep", lambda s: None)

    def go(robot, *argv, name="KUKA4"):
        monkeypatch.setattr(robotrun, "C3Bridge", lambda *a, **k: robot)
        return robotrun.main([name, *argv]), sent
    return go


def test_a_cycle_is_the_jobs_and_the_gripper_in_their_order(run):
    robot = Robot()
    code, sent = run(robot, "cycle", "113", "--over", "50")
    assert code == 0 and [j["AAS_JOB"] for j in robot.jobs] == ["2", "3", "1"]
    assert all(j["AAS_SLOT"] == "113" and j["AAS_OFFSET_Z"] == "50" for j in robot.jobs)
    assert robot.v["$OV_PRO"] == "100" and robot.v["AAS_START"] == "FALSE"
    assert sent == [robotrun.message(3, w) for w in ("open", "close", "open")]
    run(robot, "pick")
    assert robot.jobs[-1]["AAS_OFFSET_Z"] == "0"                               # not the height of the job before


@pytest.mark.parametrize("state", [{"$MODE_OP": "#AUT"}, {"$PRO_NAME1[]": '"MATRIXMAIN"'}, {"AAS_READY": "FALSE"}, {"AAS_START": "TRUE"}])
def test_nothing_is_written_when_the_robot_is_not_ready(run, state, capsys):
    robot = Robot(**state)
    assert run(robot, "home")[0] == 1 and robot.log == [] and capsys.readouterr().err


def test_an_error_ends_a_cycle_there(run, capsys):
    robot = Robot(error=92)
    code, sent = run(robot, "cycle", "125")
    assert code == 2 and len(robot.jobs) == 1 and len(sent) == 1 and "cannot reach" in capsys.readouterr().out


def test_a_program_started_again_gets_the_job_anew(run, capsys):
    class Again(Robot):
        """Started from its top while a job was asked for: it waits for Start to go off, then does the job on the next Start."""
        fresh = True

        def write(self, name, value):
            if name == "AAS_START" and value == "TRUE" and self.fresh:
                self.fresh = False
                self.v.update(AAS_START="TRUE", AAS_READY="FALSE")
            else:
                super().write(name, value)

    robot = Again()
    assert run(robot, "pick", "--over", "50")[0] == 0
    assert [j["AAS_JOB"] for j in robot.jobs] == ["2"] and robot.v["AAS_START"] == "FALSE" and "started again" in capsys.readouterr().out


def test_only_our_own_tools_and_bases_are_entered(run, tmp_path):
    robot, text = Robot(), "TOOL_DATA[6]={X 0.000,Y 0.000,Z 110.700,A 0.000,B 0.000,C 0.000}\nBASE_DATA[6]={X 1150.000,Y 1000.000,Z 134.000,A 90.000,B 0.000,C 0.000}\n"
    (tmp_path / "AaspireSet.src").write_text(text)
    assert run(robot, "set", "--from", str(tmp_path))[0] == 0 and robot.log == ["TOOL_DATA[6]", "BASE_DATA[6]"]
    robot.log.clear()
    robot.v["BASE_DATA[6]"] = "{FRAME: X 5.0, Y 0.0, Z 0.0, A 0.0, B 0.0, C 0.0}"
    assert run(robot, "set", "--from", str(tmp_path))[0] == 1 and robot.log == []
    (tmp_path / "AaspireSet.src").write_text(text.replace("BASE_DATA[6]", "BASE_DATA[1]"))
    assert run(robot, "set", "--from", str(tmp_path), "--replace")[0] == 1 and robot.log == []


def test_the_points_are_entered_with_the_bases(run, tmp_path):
    robot = Robot(**{"AAS_NEST_PITCH_Y[1]": "40.0"}, AAS_NEST_A="0.0", AAS_HOME="{E6AXIS: A1 45.0, A2 -95.3, A3 107.0, A4 0.0, A5 78.3, A6 135.0, E1 0.0}")
    (tmp_path / "AaspireSet.src").write_text("TOOL_DATA[6]={X 0.000,Y 0.000,Z 109.100,A 0.000,B 0.000,C 0.000}\n")
    (tmp_path / "AaspireVars.dat").write_text("DECL GLOBAL REAL AAS_FAST=0.1      ; m/s\nDECL GLOBAL E6AXIS AAS_HOME={A1 45.0,A2 -95.269,A3 107.337,A4 0.0,A5 77.932,A6 135.0,E1 0.0}\n"
                                             "DECL GLOBAL REAL AAS_NEST_A=90.00   ; the turn\nDECL GLOBAL REAL AAS_NEST_PITCH_Y[4]\nAAS_NEST_PITCH_Y[1]=-40.0\n")
    assert run(robot, "set", "--from", str(tmp_path))[0] == 1 and robot.log == []                # the home holds something else
    assert run(robot, "set", "--from", str(tmp_path), "--replace")[0] == 0
    assert robot.log == ["TOOL_DATA[6]", "AAS_HOME", "AAS_NEST_A", "AAS_NEST_PITCH_Y[1]"] and robot.v["AAS_NEST_A"] == "90.00"
    robot.log.clear()
    robot.v["AAS_BUSY"] = "TRUE"
    assert run(robot, "set", "--from", str(tmp_path), "--replace")[0] == 1 and robot.log == []


def test_only_kuka1_goes_lower_at_the_shuttle_and_never_under_the_place(run, capsys):
    robot = Robot(**{"$PRO_NAME1[]": '"AASPIREINFEED"'})                                       # the program from before AAS_DROP_SHUTTLE stays 1 mm high
    assert run(robot, "place", "--product", "3", "--over", "-1", name="KUKA1")[0] == 0 and float(robot.jobs[-1]["AAS_OFFSET_Z"]) == -1
    robot.log.clear()
    assert run(robot, "place", "--product", "3", "--over", "-1.5", name="KUKA1")[0] == 1 and robot.log == []
    robot.v["AAS_DROP_SHUTTLE[3]"] = "45.0"
    assert run(robot, "place", "--product", "3", "--over", "-45", name="KUKA1")[0] == 0 and float(robot.jobs[-1]["AAS_OFFSET_Z"]) == -45
    robot.log.clear()
    assert run(robot, "place", "--product", "3", "--over", "-46", name="KUKA1")[0] == 1 and robot.log == [] and "1 mm under the place" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        run(robot, "pick", "--over", "-1")


def test_the_nests_are_told_their_holders(run, capsys):
    robot = Robot(**{"AAS_HOLDS[1]": "0", "AAS_HOLDS[2]": "0"})
    assert run(robot, "nests")[0] == 0 and robot.log == [] and capsys.readouterr().out == "S3: 0 (none)\nE1: 0 (none)\n"
    assert run(robot, "nests", "E1=3", "s3=1")[0] == 0 and robot.log == ["AAS_HOLDS[2]", "AAS_HOLDS[1]"]
    assert robot.v["AAS_HOLDS[2]"] == "3" and "E1: 3 (syringes)" in capsys.readouterr().out
    for wrong in (["W1=3"], ["S3=5"], ["3"]):                                                  # W1 is KUKA1's
        with pytest.raises(SystemExit):
            run(robot, "nests", *wrong)
    robot.log.clear()
    robot.v["AAS_BUSY"] = "TRUE"
    assert run(robot, "nests", "S3=3")[0] == 1 and robot.log == []
    assert run(Robot(), "nests")[0] == 1 and "does not know what its holders contain" in capsys.readouterr().err


def test_the_second_holders_base_and_turn_are_entered(run, tmp_path):
    (tmp_path / "AaspireSet.src").write_text("BASE_DATA[7]={X 160.000,Y 90.000,Z 119.000,A 0.000,B 0.000,C 0.000}\n")
    (tmp_path / "AaspireVars.dat").write_text("DECL GLOBAL REAL AAS_NEST_A7=-90.00   ; the turn\n")
    robot = Robot(AAS_NEST_A7="0.0")
    assert run(robot, "set", "--from", str(tmp_path))[0] == 0 and robot.log == ["BASE_DATA[7]", "AAS_NEST_A7"]
    robot = Robot()                                                                            # a program that knows only its first holder
    assert run(robot, "set", "--from", str(tmp_path))[0] == 0 and robot.log == ["BASE_DATA[7]"]


def test_the_correction_of_axis_4_is_entered_where_there_is_one(run, tmp_path):
    (tmp_path / "AaspireSet.src").write_text("TOOL_DATA[6]={X 0.000,Y 0.000,Z 109.100,A 0.000,B 0.000,C 0.000}\n")
    (tmp_path / "AaspireVars.dat").write_text("DECL GLOBAL REAL AAS_TRIM4=-5.50   ; axis 4\n")
    robot = Robot(AAS_TRIM4="-5.92000")
    assert run(robot, "set", "--from", str(tmp_path), "--replace")[0] == 0 and robot.v["AAS_TRIM4"] == "-5.50"
    (tmp_path / "AaspireVars.dat").write_text("DECL GLOBAL REAL AAS_TRIM4=0.0\n")
    robot = Robot(AAS_TRIM4="")                                                                # the program from before it
    assert run(robot, "set", "--from", str(tmp_path))[0] == 0 and robot.log == ["TOOL_DATA[6]"]


def test_the_pointers_end_is_what_tip_says(run):
    robot = Robot(**{"AAS_NEST_Z[1]": "16.15", "AAS_SHUTTLE_Z[1]": "8.15"})
    run(robot, "place", "101", "--tip", "10")
    assert float(robot.jobs[-1]["AAS_OFFSET_Z"]) == pytest.approx(10 + 50 - 16.15 - 1)         # the program itself stays 1 mm high at the nest
    robot.v["AAS_NEST_Z[3]"] = "31.8"
    run(robot, "place", "301", "--tip", "10")                                                  # the syringe's nest is 22 mm higher, and so are its plugs
    assert float(robot.jobs[-1]["AAS_OFFSET_Z"]) == pytest.approx(10 + 50 + 22 - 31.8 - 1)
    run(robot, "pick", "--tip", "10")
    assert float(robot.jobs[-1]["AAS_OFFSET_Z"]) == pytest.approx(10 + 50 - 25 - 8.15)
    with pytest.raises(SystemExit):
        run(robot, "home", "--tip", "10")
    assert robotrun.over(robot, "KUKA1", "pick", 3, 10.0) == pytest.approx(10 + 50 + 22 - 31.8)      # KUKA1's nest is at pick: right down


def test_a_load_not_entered_yet_is_filled_in(run, tmp_path):
    robot = Robot(**{"LOAD_DATA[6]": "{LOAD: M -1.00000, CM {FRAME: X 0.0, Y 0.0, Z 0.0, A 0.0, B 0.0, C 0.0}, J {INERTIA: X 0.0, Y 0.0, Z 0.0}}"})
    (tmp_path / "AaspireSet.src").write_text("LOAD_DATA[6]={M 3.0,CM {X 60.0,Y 0.0,Z 80.0,A 0.0,B 0.0,C 0.0},J {X 0.045,Y 0.045,Z 0.045}}\n")
    assert run(robot, "set", "--from", str(tmp_path))[0] == 0 and robot.log == ["LOAD_DATA[6]"]
    robot.v["LOAD_DATA[6]"] = robot.v["LOAD_DATA[6]"].replace("M 3.0", "M 0.4")
    assert run(robot, "set", "--from", str(tmp_path))[0] == 1


def test_kuka5_goes_from_the_shuttle_into_the_box_without_a_slot(run):
    robot = Robot(**{"$PRO_NAME1[]": '"AASPIREREJECT"', "AAS_SHUTTLE_Z[3]": "24.75"})
    code, sent = run(robot, "cycle", "--product", "3", "--over", "50", name="KUKA5")
    assert code == 0 and [j["AAS_JOB"] for j in robot.jobs] == ["2", "3", "1"] and robot.v["AAS_PRODUCT"] == "3"
    assert all(j["AAS_SLOT"] == "0" and j["AAS_OFFSET_Z"] == "50" for j in robot.jobs)
    assert sent == [robotrun.message(1, w) for w in ("open", "close", "open")]
    assert run(robot, "pick", "--product", "3", "--tip", "10", name="KUKA5")[0] == 0           # the pointer over the holder's rim, as at KUKA4
    assert float(robot.jobs[-1]["AAS_OFFSET_Z"]) == pytest.approx(10 + 50 - 25 - 24.75)
    for wrong in (["cycle", "101"], ["place", "--tip", "10"], ["nests"]):
        with pytest.raises(SystemExit):
            run(robot, *wrong, name="KUKA5")
