"""Offline tests of the Raspberry Pi helper (deploy/pi.py)."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bench as bench_module  # noqa: E402
import pi  # noqa: E402
from bench import Axis, Bench  # noqa: E402
from modgen import SPECS, load  # noqa: E402
from pi import ONBOARD_LED, blink_commands  # noqa: E402


def test_blink_toggles_one_gpio_line_after_it_is_claimed():
    commands = blink_commands(line=17, period_ms=250)
    assert (commands[0].op, commands[0].resource, commands[0].name) == ("create_fb", "", "RES")
    assert (commands[-1].op, commands[-1].name) == ("start", "RES")
    created = {c.name: c.type for c in commands[1:] if c.op == "create_fb"}
    assert created == {"Led": "eclipse4diac::io::gpiochip::GPIOChip", "Out": "eclipse4diac::io::QX",
                       "Cycle": "iec61499::events::E_CYCLE", "Toggle": "iec61499::events::E_T_FF"}
    written = {c.destination: c.value for c in commands if c.op == "write"}
    assert (written["Led.LineNumber"], written["Led.ReadWriteMode"], written["Cycle.DT"]) == ("17", "1", "T#250ms")
    assert written["Led.VALUE"] == '"Led"' and written["Out.PARAMS"] == "'Led'"   # same handle name
    wired = [(c.source, c.destination) for c in commands if c.op == "connect"]
    # The line is claimed before QX binds to it, and the cycle starts only after both.
    assert wired.index(("START.COLD", "Led.INIT")) < wired.index(("Led.INITO", "Out.INIT"))
    assert ("Out.INITO", "Cycle.START") in wired and ("Toggle.Q", "Out.OUT") in wired


def test_default_led_is_the_onboard_act_led():
    assert ONBOARD_LED == 42


def test_the_bench_check_takes_each_modules_axis_from_its_spec():
    for name, speed in [("filling", 12.5), ("stoppering", 12.5), ("capping", 12.5)]:
        axis = Axis(load(SPECS / f"{name}.yaml"))
        assert (axis.name, axis.home, axis.speed) == ("LinearAxis", "AtHome", speed)
        assert axis.seconds(-25.0) == 25.0 / speed + 1.5        # a move's watchdog, either way


class Module:
    """A module as the bench check reaches it: its skill's states one by one, and what was called."""

    def __init__(self, states=(), broken=False, aborts=True):
        self.states, self.broken, self.aborts, self.called = list(states), broken, aborts, []

    def value(self, path):
        if self.broken:
            raise ConnectionError("the server stalled")
        if path.startswith("Skills/"):
            return self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return 0.0

    def call(self, path, *args):
        self.called.append(path)
        if path == "Module/Abort" and not self.aborts:
            raise ConnectionError("the server stalled")
        return [True, 0]


def bench_with(module, monkeypatch):
    made = Bench.__new__(Bench)
    made.ua, made.axis, made.off = module, Axis(load(SPECS / "filling.yaml")), []
    monkeypatch.setattr(made, "pwm_off", lambda why: made.off.append(why))
    return made


def test_a_skill_that_fails_is_not_waited_for(monkeypatch):
    failed, running = 4, 1
    module = Module([failed, running, running, failed])       # the first: its last run's
    made = bench_with(module, monkeypatch)
    assert made.guarded(30, lambda: module.call("Skills/MoveAxis/Start"), lambda: False, "MoveAxis", skill="MoveAxis") is False
    assert made.off == [] and module.called == ["Skills/MoveAxis/Start"]


def test_a_read_that_fails_in_a_motion_stops_the_steps_and_aborts(monkeypatch):
    module = Module([1], broken=True)
    made = bench_with(module, monkeypatch)
    assert made.guarded(30, lambda: module.call("Skills/Home/Start"), lambda: False, "Home", skill="Home") is False
    assert len(made.off) == 1 and module.called[-1] == "Module/Abort"


def test_ctrl_c_stops_the_steps_when_the_abort_fails(monkeypatch):
    module = Module([1], aborts=False)
    made = bench_with(module, monkeypatch)

    def interrupted():
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        made.guarded(30, lambda: module.call("Skills/Home/Start"), interrupted, "Home", skill="Home")
    assert made.off == ["The abort failed"]


def test_an_ssh_that_fails_is_said_and_does_not_hide_the_abort(monkeypatch, capsys):
    made = Bench.__new__(Bench)

    def late(command):
        raise bench_module.subprocess.TimeoutExpired("ssh", 30)
    monkeypatch.setattr(made, "ssh", late)
    made.pwm_off("a test")
    assert "USE THE EMERGENCY STOP" in capsys.readouterr().out


def test_the_cameras_key_is_read_from_the_stacks_env_and_never_printed(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pi, "TOOLS", tmp_path)
    for name in ("IMAGE_STORE_KEY", "IMAGE_STORE_SECRET"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(SystemExit, match="start its stack first"):
        pi.image_store_keys(None)
    (tmp_path / "aas").mkdir()
    (tmp_path / "aas" / ".env").write_text("INFLUX_TOKEN=x\nIMAGE_STORE_KEY=camera\nIMAGE_STORE_SECRET=a=b\n")
    keys = pi.image_store_keys(None)
    assert keys == {"IMAGE_STORE_KEY": "camera", "IMAGE_STORE_SECRET": "a=b"}

    ran = []
    monkeypatch.setattr(pi.subprocess, "run", lambda command, **options: ran.append((command, options.get("input"))))
    monkeypatch.setattr(pi, "ship_image", lambda *args: ran.append((["ship", args[2], *args[4]], None)))
    monkeypatch.setattr(pi, "aas", lambda args, spec: ran.append((["aas", spec.module], None)))
    pi.modpy(type("Args", (), {"keys_from": None, "host": "inspection-module", "user": "admin", "target": "pi", "spec": str(pi.INSPECTION)}))
    assert [c for c, _ in ran if c[0] in ("ship", "aas")] == [["ship", "modpy:latest", "EXTRA"], ["aas", "Inspection"]]
    command, given = ran[-1]
    assert given == b"IMAGE_STORE_KEY=camera\nIMAGE_STORE_SECRET=a=b\n" and "SPEC=%s" in command[-1] and "inspection.yaml" in command[-1]
    assert not any("a=b" in part for c, _ in ran for part in c) and "a=b" not in capsys.readouterr().out


def test_a_module_run_in_python_has_its_aasx_file_beside_its_program(monkeypatch, capsys):
    from types import SimpleNamespace
    aasx = pytest.importorskip("modreg.aasx")
    sent = []
    monkeypatch.setattr(aasx, "of", lambda profiles, title: f"PK {title} {len(profiles)}".encode())
    monkeypatch.setattr(pi, "ssh", lambda args, command, stdin=None: sent.append((command, stdin)))
    pi.aas(SimpleNamespace(spec=str(pi.INSPECTION), target="pi", host="172.20.100.148", user="admin"))
    (command, data), = sent
    assert data == b"PK Inspection 2" and "cd ~/modpy/manifest" in command and "forte" not in command
    for fn in (pi.module, pi.modpy):                  # each says who runs it
        wrong = pi.INSPECTION if fn is pi.module else pi.SPEC
        with pytest.raises(SystemExit, match="is run"):
            fn(SimpleNamespace(spec=str(wrong), target="pi", host="x", user="admin"))


def test_only_the_modules_aasx_file_is_sent_and_forte_is_left_alone(monkeypatch, capsys):
    from types import SimpleNamespace
    aasx = pytest.importorskip("modreg.aasx")
    sent = []
    monkeypatch.setattr(aasx, "of", lambda profiles, title: f"PK {title} {len(profiles)}".encode())
    monkeypatch.setattr(pi, "ssh", lambda args, command, stdin=None: sent.append((command, stdin)))
    monkeypatch.setattr(pi, "compose", lambda args, command: sent.append((command, None)))
    pi.aas(SimpleNamespace(spec=str(pi.SPECS / "stoppering.yaml"), target="pi", host="172.20.100.155", user="admin"))
    (command, data), (started, _) = sent
    assert data == b"PK Stoppering 3" and 'mv new.tmp "Stoppering.aasx"' in command and started == "up -d manifest"
    assert "restart" not in command and "fboot" not in command
    assert "http://172.20.100.155:8088/Stoppering.aasx" in capsys.readouterr().out
