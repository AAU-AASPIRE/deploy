"""gripper.py against a fake ESP32 that answers each line, as the lab's does."""
from __future__ import annotations

import socket
import threading

import gripper


class FakeEsp:
    def __init__(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.lines: list[str] = []
        self.connections = 0
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            self.connections += 1
            with conn, conn.makefile("rb") as reader:
                for line in reader:
                    self.lines.append(line.decode().strip())
                    conn.sendall(b"OK\n")

    def close(self):
        self.server.close()


def test_the_messages_turn_one_pin_off_before_the_other_on():
    assert gripper.message(1, "close") == "SET 2 0\nSET 11 1\n"
    assert gripper.message(1, "open") == "SET 11 0\nSET 2 1\n"
    assert gripper.message(3, "close") == "SET 6 0\nSET 4 1\n"
    assert gripper.message(3, "open") == "SET 4 0\nSET 6 1\n"
    assert gripper.message(2, "open") == "SET 0 0\nSET 8 1\n"


def test_a_cycle_sends_only_to_the_gripper_named_and_waits_for_each_answer(capsys):
    esp = FakeEsp()
    try:
        code = gripper.main(["cycle", "3", "--times", "2", "--hold", "0", "--yes",
                             "--host", "127.0.0.1", "--port", str(esp.port)])
    finally:
        esp.close()
    assert code == 0
    assert esp.lines == ["SET 6 0", "SET 4 1", "SET 4 0", "SET 6 1"] * 2
    assert esp.connections == 1
    assert capsys.readouterr().out.count("answered ['OK', 'OK']") == 4


def test_a_dry_run_and_a_no_send_nothing(monkeypatch):
    esp = FakeEsp()
    try:
        target = ["--host", "127.0.0.1", "--port", str(esp.port)]
        assert gripper.main(["close", "1", "--dry-run", *target]) == 0
        monkeypatch.setattr("builtins.input", lambda _prompt: "n")
        assert gripper.main(["close", "1", *target]) == 1
    finally:
        esp.close()
    assert esp.lines == [] and esp.connections == 0


def test_no_answer_is_a_failure_not_a_success():
    server = socket.create_server(("127.0.0.1", 0))           # accepts, never answers
    port = server.getsockname()[1]
    try:
        assert gripper.main(["open", "2", "--yes", "--timeout", "0.5",
                             "--host", "127.0.0.1", "--port", str(port)]) == 2
    finally:
        server.close()
