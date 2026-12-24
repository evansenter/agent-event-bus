"""Tests for the Host header check (DNS rebinding protection)."""

import pytest
from starlette.testclient import TestClient

from agent_event_bus import server

TOOLS_LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
ACCEPT = {"Accept": "application/json, text/event-stream"}


def _list_tools(host: str) -> int:
    client = TestClient(
        server.create_app(), base_url="http://localhost", client=("127.0.0.1", 5000)
    )
    with client:
        return client.post("/mcp", json=TOOLS_LIST, headers={**ACCEPT, "Host": host}).status_code


@pytest.mark.parametrize(
    "host",
    [
        "localhost:8080",
        "LOCALHOST",
        "127.0.0.1:8080",
        "[::1]:8080",
        "100.64.0.1:8080",
        "box.tail1.ts.net",
        "box.tail1.ts.net.",
    ],
)
def test_known_hosts_are_served(host):
    assert _list_tools(host) == 200


@pytest.mark.parametrize(
    "host", ["evil.example:8080", "ts.net.evil.example", "localhost.evil.example", ""]
)
def test_other_domains_are_rejected(host):
    assert _list_tools(host) == 421


def test_extra_hosts_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("AGENT_EVENT_BUS_ALLOWED_HOSTS", "my-server, other.example")
    assert _list_tools("my-server:8080") == 200
    assert _list_tools("other.example") == 200
    assert _list_tools("evil.example") == 421


def test_disabling_auth_keeps_the_host_check(monkeypatch):
    monkeypatch.setenv("AGENT_EVENT_BUS_AUTH_DISABLED", "1")
    assert _list_tools("evil.example") == 421
