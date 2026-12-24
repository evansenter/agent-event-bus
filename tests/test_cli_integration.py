"""Runs agent-event-bus-cli as a real process against a real server.

test_cli.py mocks call_tool, so it cannot see what hooks and scripts depend
on: the exit code, and which stream each kind of output lands on.
"""

import json
import os
import socket
import subprocess
import sys
import time

import pytest
import requests

from agent_event_bus.cli import BusToolError, call_tool

STARTUP_TIMEOUT = 30


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def process_env(tmp_path_factory):
    """Environment for both processes, with nothing pointing at real data."""
    home = tmp_path_factory.mktemp("home")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("AGENT_EVENT_BUS_") and k not in ("CLAUDE_CODE_SESSION_ID", "DEV_MODE")
    }
    return env | {
        "HOME": str(home),
        "AGENT_EVENT_BUS_DB": str(home / "bus.db"),
        "AGENT_EVENT_BUS_LOG": str(home / "bus.log"),
        "AGENT_EVENT_BUS_TESTING": "1",
        "AGENT_EVENT_BUS_AUTH_DISABLED": "1",
        "PYTHONIOENCODING": "utf-8",
    }


@pytest.fixture(scope="module")
def server_url(process_env, tmp_path_factory):
    port = _free_port()
    output = tmp_path_factory.mktemp("server") / "output.txt"
    with output.open("w") as out:
        server = subprocess.Popen(
            [sys.executable, "-m", "agent_event_bus.server"],
            env=process_env | {"HOST": "127.0.0.1", "PORT": str(port)},
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    try:
        deadline = time.monotonic() + STARTUP_TIMEOUT
        while True:
            try:
                requests.get(f"http://127.0.0.1:{port}/health", timeout=1).raise_for_status()
                break
            except requests.exceptions.RequestException:
                if server.poll() is not None or time.monotonic() > deadline:
                    pytest.fail(f"server did not start:\n{output.read_text()}")
                time.sleep(0.1)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()


@pytest.fixture
def run_cli(process_env, server_url):
    def run(*args, url=server_url):
        return subprocess.run(
            [sys.executable, "-m", "agent_event_bus.cli", "--url", url, *args],
            env=process_env,
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )

    return run


@pytest.fixture
def unreachable_url():
    # Fully closed, not bound-but-idle: macOS leaves those connections hanging
    return f"http://127.0.0.1:{_free_port()}/mcp"


UNKNOWN_SESSION = [
    ("events", "--session-id", "nope", "--resume"),
    ("ack", "--session-id", "nope", "--cursor", "1"),
]


class TestSuccess:
    def test_non_ascii_text_survives_publish_and_read(self, run_cli):
        payload = "é ✓ 🦆"
        published = run_cli("publish", "--type", "non_ascii", "--payload", payload)
        assert published.returncode == 0, published.stderr

        as_json = run_cli("events", "--include", "non_ascii", "--json")
        assert as_json.returncode == 0, as_json.stderr
        assert [e["payload"] for e in json.loads(as_json.stdout)["events"]] == [payload]

        as_text = run_cli("events", "--include", "non_ascii")
        assert payload in as_text.stdout

    def test_register_keeps_stdout_parseable(self, run_cli):
        result = run_cli("register", "--name", "it", "--client-id", "it-register")

        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["session_id"] == "it-register"
        assert "Registered as:" in result.stderr


class TestServerReportedErrors:
    @pytest.mark.parametrize("args", UNKNOWN_SESSION, ids=lambda a: a[0])
    def test_json_error_goes_to_stdout(self, run_cli, args):
        result = run_cli(*args, "--json")

        assert result.returncode == 1
        assert json.loads(result.stdout)["error"] == "Session not found"
        assert result.stderr == ""

    @pytest.mark.parametrize(
        "args", [*UNKNOWN_SESSION, ("unregister", "--session-id", "nope")], ids=lambda a: a[0]
    )
    def test_readable_error_goes_to_stderr(self, run_cli, args):
        result = run_cli(*args)

        assert result.returncode == 1
        assert result.stdout == ""
        assert result.stderr == "Error: Session not found\n"

    def test_deleted_session_can_be_told_apart(self, run_cli):
        """A polling hook stops on session_deleted, so it must reach stdout."""
        assert run_cli("register", "--client-id", "it-deleted").returncode == 0
        assert run_cli("unregister", "--session-id", "it-deleted").returncode == 0

        as_json = run_cli("events", "--session-id", "it-deleted", "--json")
        assert as_json.returncode == 1
        assert json.loads(as_json.stdout)["session_deleted"] is True

        as_text = run_cli("events", "--session-id", "it-deleted")
        assert as_text.returncode == 1
        assert "Call register_session" in as_text.stderr

    @pytest.mark.parametrize("verb", ["enable", "disable", "unregister"])
    def test_unknown_webhook(self, run_cli, verb):
        result = run_cli("webhook", verb, "999")

        assert result.returncode == 1
        assert result.stdout == ""
        assert "Webhook not found" in result.stderr

    def test_real_tool_failure_shows_the_reason(self, server_url):
        """The CLI never sends bad arguments itself, but a CLI newer than its
        server does. Called directly to pin the real server's error format."""
        with pytest.raises(BusToolError, match="unexpected_argument"):
            call_tool("list_sessions", {"unexpected_argument": 1}, url=server_url)

        with pytest.raises(BusToolError, match="Unknown tool"):
            call_tool("no_such_tool", {}, url=server_url)


class TestTransportErrors:
    """No server answered, so there is no error object: --json changes nothing."""

    @pytest.mark.parametrize(
        "args",
        [
            ("sessions",),
            ("publish", "--type", "t", "--payload", "x"),
            ("events",),
            ("events", "--json"),
        ],
        ids=" ".join,
    )
    def test_unreachable_server(self, run_cli, unreachable_url, args):
        result = run_cli(*args, url=unreachable_url)

        assert result.returncode == 1
        assert result.stdout == ""
        assert "Cannot connect to agent event bus" in result.stderr
        assert "Start with: agent-event-bus" in result.stderr
        assert "Traceback" not in result.stderr

    def test_http_error(self, run_cli, server_url):
        result = run_cli("events", url=server_url.replace("/mcp", "/missing"))

        assert result.returncode == 1
        assert result.stdout == ""
        assert "404" in result.stderr
        assert "Traceback" not in result.stderr


class TestUsageErrors:
    @pytest.mark.parametrize(
        ("args", "code", "message"),
        [
            (("events", "--resume"), 1, "--resume requires --session-id"),
            (("unregister",), 1, "Must provide --session-id or --client-id"),
            (("ack", "--cursor", "1"), 1, "ack requires --session-id"),
            (("bogus",), 2, "invalid choice"),
        ],
        ids=lambda v: " ".join(v) if isinstance(v, tuple) else None,
    )
    def test_exit_code_and_message(self, run_cli, args, code, message):
        result = run_cli(*args)

        assert result.returncode == code
        assert result.stdout == ""
        assert message in result.stderr
