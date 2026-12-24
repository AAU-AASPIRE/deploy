"""Offline tests of the research server's deploy script (deploy/lab_server.py): what counts as running, and the
stack's .env."""
import ast
import io
from pathlib import Path
import re
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import aas  # noqa: E402
import lab_server  # noqa: E402


def test_running_and_healthy_is_ready_and_the_vocabulary_load_may_end():
    found = [{"Service": "mongo", "State": "running", "Health": "healthy"},
             {"Service": "zenohd", "State": "running", "Health": ""},
             {"Service": "state-store-vocabulary", "State": "exited", "ExitCode": 0}]
    assert lab_server.unready(found) == []


def test_starting_unhealthy_exited_or_a_failed_load_is_not():
    found = [{"Service": "dmp", "State": "running", "Health": "starting"},
             {"Service": "aas-web-ui", "State": "exited", "Health": ""},
             {"Service": "state-store-vocabulary", "State": "exited", "ExitCode": 7}]
    assert lab_server.unready(found) == ["dmp running starting", "aas-web-ui exited", "state-store-vocabulary exited 7"]


def test_the_env_keeps_its_secrets_and_gets_the_servers_address(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    monkeypatch.setattr(aas, "ENV", env)
    lab_server.environment("172.20.100.172")
    first = env.read_text().splitlines()
    names = ["INFLUX_PASSWORD", "INFLUX_TOKEN", "IMAGE_STORE_KEY", "IMAGE_STORE_SECRET", "PUBLIC_HOST", "MQTT_ADDRESS"]
    assert [line.split("=")[0] for line in first] == names
    lab_server.environment("172.20.100.173")
    again = env.read_text().splitlines()
    assert again[:4] == first[:4] and again[4:] == ["PUBLIC_HOST=172.20.100.173", "MQTT_ADDRESS=172.20.100.173"]


def test_an_env_from_before_the_image_store_gets_its_key_and_keeps_the_rest(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("INFLUX_PASSWORD=a\nINFLUX_TOKEN=b\nOTHER=c\n")
    monkeypatch.setattr(aas, "ENV", env)
    monkeypatch.setattr(aas, "compose", lambda *args, **options: None)
    monkeypatch.setattr(aas, "bucket", lambda name: None)              # else it asks this computer's InfluxDB
    aas.up(type("Args", (), {"agents": False, "stations": False, "camera": False, "orders": False, "scheduler": False}))
    lines = env.read_text().splitlines()
    assert lines[:3] == ["INFLUX_PASSWORD=a", "INFLUX_TOKEN=b", "OTHER=c"] and lines[3] == "IMAGE_STORE_KEY=camera"
    assert lines[4].startswith("IMAGE_STORE_SECRET=") and len(lines) == 5


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """A remote repository and its clone, as the only one of the stack."""
    def git(*args, cwd):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True, capture_output=True)
    remote, clone = tmp_path / "remote", tmp_path / "root" / "tool"
    remote.mkdir()
    git("init", "-b", "main", cwd=remote)
    (remote / "a.txt").write_text("one")
    git("add", "a.txt", cwd=remote)
    git("commit", "-m", "one", cwd=remote)
    clone.parent.mkdir()
    git("clone", str(remote), str(clone), cwd=tmp_path)
    (remote / "a.txt").write_text("two")
    git("commit", "-am", "two", cwd=remote)
    monkeypatch.setattr(lab_server, "ROOT", clone.parent)
    monkeypatch.setattr(lab_server, "REPOS", [("tool", str(remote), "main")])
    return clone, git


def test_a_pull_takes_what_is_pushed(workspace):
    clone, _ = workspace
    (clone / "notes.txt").write_text("not tracked: kept")
    assert lab_server.pull() is False
    assert (clone / "a.txt").read_text() == "two" and (clone / "notes.txt").exists()


def test_a_pull_stops_before_it_loses_work(workspace):
    clone, git = workspace
    (clone / "a.txt").write_text("mine")
    with pytest.raises(SystemExit, match="tool: 1 changed files"):
        lab_server.pull()
    git("commit", "-am", "mine", cwd=clone)
    with pytest.raises(SystemExit, match="tool: 1 commits not pushed"):
        lab_server.pull()
    assert (clone / "a.txt").read_text() == "mine"


def test_it_deploys_on_the_lab_server_only(monkeypatch):
    monkeypatch.setattr(lab_server, "address", lambda: "172.20.100.50")
    monkeypatch.setattr(lab_server, "pull", lambda: pytest.fail("pulled"))
    monkeypatch.setattr(lab_server, "compose", lambda *a, **k: pytest.fail("composed"))
    for command in ("deploy", "pull", "down"):
        with pytest.raises(SystemExit, match="not the lab server"):
            lab_server.main([command])


def test_every_repository_the_stack_builds_from_is_pulled():
    names = {name for name, _, _ in lab_server.REPOS}
    compose = (lab_server.STACK / "compose.yaml").read_text(encoding="utf-8")
    dockerfile = (lab_server.STACK / "services.Dockerfile").read_text(encoding="utf-8")
    for needed in ("state-store", "aas-camel-dmp", "basyx-aas-web-ui"):
        assert needed in compose and needed in names
    for line in dockerfile.splitlines():
        if line.startswith("COPY "):
            assert line.split()[1].split("/")[0] in names


def test_the_images_aas_model_carries_its_schemas():
    """Without its own copy an installed aas-model fetches the schemas at import: no services without internet."""
    model, = {pin for name in ("services.Dockerfile", "orders.Dockerfile")
              for pin in re.findall(r"aas-model/archive/([0-9a-f]{40})", (lab_server.STACK / name).read_text(encoding="utf-8"))}
    checkout = lab_server.STACK.parents[1] / "aas-model"
    tree = subprocess.run(["git", "-C", str(checkout), "ls-tree", "--name-only", model, "src/aas_model/mqtt_schemas/"],
                          capture_output=True, text=True)
    if tree.returncode:
        pytest.skip("no aas-model checkout with the pinned commit beside this repository")
    assert "src/aas_model/mqtt_schemas/command.schema.json" in tree.stdout


def test_the_registrations_image_has_the_packages_it_imports():
    """lab-registration runs register.py of this repository in the services' image (server.yaml)."""
    dockerfile = (lab_server.STACK / "services.Dockerfile").read_text(encoding="utf-8").lower()
    scripts = [lab_server.DEPLOY / name for name in ("register.py", "reconcile.py", "switch.py")]
    imported = set()
    for script in scripts:
        for node in ast.walk(ast.parse(script.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module.split(".")[0])
    ours = {path.stem for path in lab_server.DEPLOY.glob("*.py")} | {"modgen", "modreg"}
    for package in imported - ours - set(sys.stdlib_module_names):
        assert f'"{ {"yaml": "pyyaml"}.get(package, package) }' in dockerfile, package


def test_a_state_store_without_its_vocabulary_is_said(monkeypatch):
    """The container that loads it ends either way, and the store runs on empty."""
    answers = iter([b'{"boolean": false}', b'{"boolean": false}', b'{"boolean": true}'])
    monkeypatch.setattr(aas.urllib.request, "urlopen", lambda *_, **__: io.BytesIO(next(answers)))
    monkeypatch.setattr(aas.time, "sleep", lambda _: None)
    assert "NO VOCABULARY" in aas.vocabulary()
    assert aas.vocabulary(wait=30) == "State store: vocabulary loaded"      # (still loading at the first look)

    def silent(*_, **__):
        raise ConnectionRefusedError("refused")
    monkeypatch.setattr(aas.urllib.request, "urlopen", silent)
    assert "does not answer" in aas.vocabulary()


def test_a_new_script_pulls_again(monkeypatch):
    """The script that was replaced pulled by its own list of repositories: the new one goes by its own."""
    ran = []

    class Gone(Exception):
        pass

    def execv(_, command):
        ran.extend(command)
        raise Gone

    monkeypatch.setattr(lab_server, "address", lambda: lab_server.SERVER)
    monkeypatch.setattr(lab_server, "pull", lambda: True)
    monkeypatch.setattr(lab_server.os, "execv", execv)
    with pytest.raises(Gone):
        lab_server.main(["deploy"])
    assert "deploy" in ran and "--no-pull" not in ran
