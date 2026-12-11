"""Offline tests of the research server's deploy script (deploy/lab_server.py): what counts as running, and the
stack's .env."""
from pathlib import Path
import sys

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
    assert [line.split("=")[0] for line in first] == ["INFLUX_PASSWORD", "INFLUX_TOKEN", "PUBLIC_HOST", "MQTT_ADDRESS"]
    lab_server.environment("172.20.100.173")
    again = env.read_text().splitlines()
    assert again[:2] == first[:2] and again[2:] == ["PUBLIC_HOST=172.20.100.173", "MQTT_ADDRESS=172.20.100.173"]


def test_every_repository_the_stack_builds_from_is_pulled():
    names = {name for name, _, _ in lab_server.REPOS}
    compose = (lab_server.STACK / "compose.yaml").read_text(encoding="utf-8")
    dockerfile = (lab_server.STACK / "services.Dockerfile").read_text(encoding="utf-8")
    for needed in ("state-store", "aas-camel-dmp", "basyx-aas-web-ui"):
        assert needed in compose and needed in names
    for line in dockerfile.splitlines():
        if line.startswith("COPY "):
            assert line.split()[1].split("/")[0] in names
