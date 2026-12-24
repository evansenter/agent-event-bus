"""Host header check that protects loopback clients from DNS rebinding."""

import ipaddress
import json
import logging
import os

logger = logging.getLogger("agent-event-bus")


def _hostname(raw_host: str) -> str:
    """Strip the port, IPv6 brackets and any trailing dot from a Host header."""
    if raw_host.startswith("["):
        return raw_host[1:].split("]", 1)[0].lower()
    return raw_host.rsplit(":", 1)[0].lower().rstrip(".")


class HostCheckMiddleware:
    """Reject requests whose Host is a domain this server doesn't answer to.

    Loopback clients skip Tailscale auth, so without this a web page could point
    its own domain at 127.0.0.1 and call the tools from the user's browser. Such
    a request always carries the page's domain in Host.

    IP addresses are allowed, because a rebound request never has one. So are
    localhost, *.ts.net (what `tailscale serve` forwards) and any comma-separated
    names in AGENT_EVENT_BUS_ALLOWED_HOSTS. The bridge has its own, stricter check
    (_HostAllowlistMiddleware), since it knows exactly which hosts reach it.
    """

    def __init__(self, app):
        self.app = app
        extra = os.environ.get("AGENT_EVENT_BUS_ALLOWED_HOSTS", "")
        self.allowed = {"localhost"} | {h.strip().lower() for h in extra.split(",") if h.strip()}

    def _is_allowed(self, host: str) -> bool:
        if host in self.allowed or host.endswith(".ts.net"):
            return True
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return False
        return True

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw_host = dict(scope.get("headers") or []).get(b"host", b"").decode("latin-1")
        if self._is_allowed(_hostname(raw_host)):
            await self.app(scope, receive, send)
            return

        logger.warning(
            f"Rejected request for unknown host {raw_host!r} - if this is a legitimate name "
            "for this server, add it to AGENT_EVENT_BUS_ALLOWED_HOSTS"
        )
        body = json.dumps({"error": f"unexpected Host {raw_host!r}"}).encode()
        headers = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
        ]
        await send({"type": "http.response.start", "status": 421, "headers": headers})
        await send({"type": "http.response.body", "body": body})
