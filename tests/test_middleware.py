"""Tests for middleware formatting functions."""

from unittest.mock import patch

import pytest

from agent_event_bus.middleware import (
    _BOLD,
    _CYAN,
    _DIM,
    _GREEN,
    _MAGENTA,
    _RED,
    TailscaleAuthMiddleware,
    _format_args,
    _format_list,
    _format_result,
    _format_session_id_value,
    _get_active_sessions_map,
    _is_human_readable_id,
    _lookup_session_display_id,
    _parse_sse_response,
)


class TestFormatArgs:
    """Tests for _format_args function."""

    def test_empty_args(self):
        """Empty args returns empty string."""
        assert _format_args({}) == ""

    def test_simple_args(self):
        """Simple args are formatted as key=value."""
        result = _format_args({"limit": 10})
        assert "limit=10" in result

    def test_string_args(self):
        """String values are JSON-quoted."""
        result = _format_args({"type": "test"})
        assert 'type="test"' in result

    def test_highlighted_fields(self):
        """name and channel are highlighted with bold values."""
        result = _format_args({"name": "my-feature"})
        assert _CYAN in result
        assert _BOLD in result
        assert "name" in result
        assert "my-feature" in result

    def test_session_id_human_readable(self):
        """Human-readable session_id is shown bold."""
        result = _format_args({"session_id": "brave-tiger"})
        assert _CYAN in result
        assert _BOLD in result
        assert "session_id" in result
        assert "brave-tiger" in result

    def test_session_id_uuid_truncated(self):
        """UUID session_id is dimmed and truncated."""
        result = _format_args({"session_id": "b712a0ba-1ee6-4c18-a647-31a785147665"})
        assert _CYAN in result
        assert _DIM in result
        assert "session_id" in result
        assert "b712a0ba" in result  # First 8 chars
        assert "1ee6" not in result  # Rest is truncated

    def test_multiple_args(self):
        """Multiple args are comma-separated."""
        result = _format_args({"limit": 10, "order": "desc"})
        assert "limit=10" in result
        assert 'order="desc"' in result
        assert ", " in result


class TestFormatList:
    """Tests for _format_list function."""

    def test_empty_list(self):
        """Empty list shows 'empty'."""
        result = _format_list([])
        assert "empty" in result
        assert _DIM in result

    def test_session_list(self):
        """List with session_id shows names with formatting."""
        items = [
            {"session_id": "brave-tiger"},
            {"session_id": "happy-falcon"},
        ]
        result = _format_list(items)
        assert "brave-tiger" in result
        assert "happy-falcon" in result
        # Human-readable IDs use BOLD when not in DB (no lookup)
        assert _BOLD in result

    def test_channel_list(self):
        """List with channel+subscribers shows channel names."""
        items = [
            {"channel": "all", "subscribers": 5},
            {"channel": "repo:test", "subscribers": 2},
        ]
        result = _format_list(items)
        assert "all" in result
        assert "repo:test" in result

    def test_generic_list(self):
        """List without session_id/channel shows count."""
        items = [{"foo": "bar"}, {"baz": "qux"}]
        result = _format_list(items)
        assert "2 items" in result


class TestAckLogsTheCursorMove:
    """An ack's whole observable effect is the cursor move.

    The success dict carries session_id, so the generic session branch would
    swallow it and every ack would log as `session=brave-trex` - the same
    shape-swallowing that hid #140's errors, in the one tool where the moved
    value IS the event worth logging.
    """

    def _plain(self, result):
        import re

        return re.sub(r"\033\[[0-9;]*m", "", _format_result(result))

    def test_shows_the_movement_not_the_session(self):
        out = self._plain(
            {
                "success": True,
                "session_id": "drain-1",
                "cursor": "55",
                "previous_cursor": "42",
            }
        )
        assert out == "cursor 42 → 55"

    def test_first_ack_names_the_starting_point(self):
        out = self._plain(
            {"success": True, "session_id": "d", "cursor": "7", "previous_cursor": None}
        )
        assert out == "cursor start → 7"

    def test_a_refused_ack_still_logs_as_an_error(self):
        """The error branch stays above this one."""
        out = self._plain(
            {"error": "Cursor 9 is ahead of the newest event (5)", "session_id": "d", "cursor": "5"}
        )
        assert out.startswith("ERROR:")


class TestToolColorRoster:
    """The color map is keyed by tool name, so a rename silently drops a tool
    into the default green - a log-legibility regression no test would catch.
    The MCP registry itself is pinned this way in test_hardening.py; this
    closes the same gap one layer down."""

    def test_every_colored_tool_is_a_registered_tool(self):
        """One direction only, deliberately. The reverse - every tool has a
        color - is not the contract: most tools belong in the default bucket,
        and only the category (write / read / everything else) decides. So
        this cannot catch the omission that actually happened, ack_events
        sitting in green until it was noticed by eye; nothing here should be
        read as evidence the map is fully covered."""
        from agent_event_bus.middleware import _TOOL_COLORS
        from conftest import registered_tools

        unknown = set(_TOOL_COLORS) - {t.name for t in registered_tools()}
        assert not unknown, f"_TOOL_COLORS names tools that do not exist: {sorted(unknown)}"


class TestFormatResult:
    """Tests for _format_result function."""

    def test_session_id_result(self):
        """Result with session_id shows session=name with formatting."""
        result = _format_result({"session_id": "tender-hawk"})
        # Human-readable ID is formatted with BOLD when no DB lookup
        assert "tender-hawk" in result
        assert "session=" in result
        assert _BOLD in result

    def test_events_result_empty(self):
        """Empty events result shows 0 events."""
        result = _format_result({"events": [], "next_cursor": "0"})
        assert "0 events" in result
        assert "cursor=0" in result

    def test_events_result_with_count(self):
        """Events result shows count and cursor."""
        events = [
            {"id": 1, "session_id": "test", "timestamp": "2026-01-01T12:00:00"},
            {"id": 2, "session_id": "test", "timestamp": "2026-01-01T12:05:00"},
        ]
        result = _format_result({"events": events, "next_cursor": "2"})
        assert "2 events" in result
        assert "cursor=2" in result

    def test_events_result_with_publishers(self):
        """Events result shows unique publishers."""
        events = [
            {"id": 1, "session_id": "brave-tiger", "timestamp": "2026-01-01T12:00:00"},
            {"id": 2, "session_id": "happy-falcon", "timestamp": "2026-01-01T12:05:00"},
        ]
        # Mock active sessions map (session_id → display_id)
        with patch(
            "agent_event_bus.middleware._get_active_sessions_map",
            return_value={"brave-tiger": "brave-tiger", "happy-falcon": "happy-falcon"},
        ):
            result = _format_result({"events": events, "next_cursor": "2"})
            assert "from:" in result
            assert "brave-tiger" in result
            assert "happy-falcon" in result

    def test_events_result_excludes_anonymous(self):
        """Anonymous publishers are not shown."""
        events = [
            {"id": 1, "session_id": "anonymous", "timestamp": "2026-01-01T12:00:00"},
        ]
        result = _format_result({"events": events, "next_cursor": "1"})
        assert "from:" not in result

    def test_events_result_excludes_uuids(self):
        """UUID session_ids are not shown (only human-readable names)."""
        events = [
            {
                "id": 1,
                "session_id": "b712a0ba-1ee6-4c18-a647-31a785147665",
                "timestamp": "2026-01-01T12:00:00",
            },
            {"id": 2, "session_id": "5f296cf4", "timestamp": "2026-01-01T12:05:00"},
        ]
        result = _format_result({"events": events, "next_cursor": "2"})
        assert "from:" not in result  # No human-readable IDs, so no "from:"

    def test_events_result_timespan_order_independent(self):
        """Timespan always shows oldest→newest regardless of event order."""
        # Events in reverse chronological order (desc)
        events = [
            {"id": 2, "session_id": "brave-tiger", "timestamp": "2026-01-01T12:30:00"},
            {"id": 1, "session_id": "brave-tiger", "timestamp": "2026-01-01T12:00:00"},
        ]
        # Mock active sessions map for consistent behavior
        with patch(
            "agent_event_bus.middleware._get_active_sessions_map",
            return_value={"brave-tiger": "brave-tiger"},
        ):
            result = _format_result({"events": events, "next_cursor": "2"})
            # Should show oldest→newest: 12:00→12:30
            assert "2026-01-01T12:00" in result
            assert "2026-01-01T12:30" in result
            assert "→" in result

    def test_event_id_result(self):
        """Result with event_id shows event #N."""
        result = _format_result({"event_id": 42, "channel": "all"})
        assert "event #42" in result
        assert "[all]" in result
        assert _MAGENTA in result

    def test_success_true_result(self):
        """Success=true shows OK."""
        result = _format_result({"success": True})
        assert "OK" in result
        assert _GREEN in result

    def test_success_false_result(self):
        """Success=false shows FAILED."""
        result = _format_result({"success": False})
        assert "FAILED" in result
        assert _RED in result

    def test_error_result(self):
        """Error result shows ERROR: message."""
        result = _format_result({"error": "Something went wrong"})
        assert "ERROR:" in result
        assert "Something went wrong" in result

    def test_deleted_session_resolves_to_display_id(self):
        """The #140 detection procedure is "grep the log for the display_id",
        so a deleted session's calls must still log under its name rather than
        a truncated UUID."""
        from agent_event_bus import server

        reg = server._register_session_impl(name="log-lookup", client_id="log-lookup-client")
        server.storage.delete_session(reg["session_id"])

        assert _lookup_session_display_id(reg["session_id"]) == reg["display_id"]

    def test_error_wins_over_session_id(self):
        """An error about a session still carries session_id; rendering it as
        a plain session result is how #140 hid in the log for four months."""
        result = _format_result(
            {
                "error": "Session deleted",
                "session_deleted": True,
                "session_id": "tender-hawk",
                "display_id": "tender-hawk",
            }
        )
        assert "ERROR:" in result
        assert "Session deleted" in result
        assert "session=" not in result

    def test_deleted_publisher_is_named_on_a_stored_event(self):
        """#144 stores the event and flags it, so there is no "error" key to
        catch it - and the generic session_id branch would render an orphaned
        publisher as an ordinary register."""
        result = _format_result(
            {
                "event_id": 4211,
                "channel": "all",
                "session_deleted": True,
                "session_id": "stale-id",
                "display_id": "grand-bison",
            }
        )
        assert "event #4211" in result
        assert "grand-bison" in result
        assert "session=" not in result

    def test_normal_publish_is_unchanged(self):
        result = _format_result({"event_id": 7, "channel": "all"})
        assert "event #7" in result
        assert "deleted" not in result

    def test_real_flagged_publish_result_renders_as_deleted(self):
        """The other tests here hand-build the dict, so nothing ties this
        renderer to the shape _publish_event_impl actually produces: rename a
        key there and the server tests still pass (they assert on the
        response), these still pass (they assert on a literal), and `make logs`
        quietly falls back to rendering an orphaned publisher as a register.
        This is the one assertion that spans both."""
        from agent_event_bus import server

        reg = server._register_session_impl(name="log-publish", client_id="log-publish-client")
        server.storage.delete_session(reg["session_id"])

        published = server._publish_event_impl(
            event_type="note", payload="orphaned", session_id=reg["session_id"]
        )

        rendered = _format_result(published)
        assert "from deleted" in rendered
        assert reg["display_id"] in rendered

    def test_flagged_call_without_event_details_still_names_the_session(self):
        """The branch is keyed on session_deleted, not on session_deleted plus
        event_id: a flagging disposition carries no "error" to catch it, so
        anything missing this guard renders as an ordinary register."""
        result = _format_result({"session_deleted": True, "display_id": "grand-bison"})
        assert "grand-bison" in result
        assert "session=" not in result

    def test_structured_content_unwrapping(self):
        """FastMCP structuredContent wrapper is unwrapped."""
        wrapped = {
            "structuredContent": {"session_id": "test-session"},
            "content": [],
            "isError": False,
        }
        result = _format_result(wrapped)
        # Human-readable ID is formatted with BOLD when no DB lookup
        assert "session=" in result
        assert "test-session" in result

    def test_content_only_json_extraction(self):
        """FastMCP content-only responses extract JSON from content array."""
        # When structuredContent is missing, extract from content array
        wrapped = {
            "content": [{"type": "text", "text": '{"events": [], "next_cursor": "0"}'}],
            "isError": False,
        }
        result = _format_result(wrapped)
        # Should recognize the events format and format it properly
        assert "0 events" in result
        assert "cursor=0" in result

    def test_content_only_json_extraction_session(self):
        """Content-only extraction works for session results."""
        wrapped = {
            "content": [{"type": "text", "text": '{"session_id": "brave-tiger"}'}],
            "isError": False,
        }
        result = _format_result(wrapped)
        assert "session=" in result
        assert "brave-tiger" in result

    def test_content_only_invalid_json_fallback(self):
        """Invalid JSON in content array falls through gracefully."""
        wrapped = {
            "content": [{"type": "text", "text": "not valid json {"}],
            "isError": False,
        }
        result = _format_result(wrapped)
        # Falls through to fallback - shows keys of original dict
        assert "content" in result or "isError" in result

    def test_content_only_empty_array(self):
        """Empty content array falls through gracefully."""
        wrapped = {
            "content": [],
            "isError": False,
        }
        result = _format_result(wrapped)
        # Falls through to fallback
        assert "content" in result or "isError" in result

    def test_content_only_missing_text_field(self):
        """Content item without text field falls through gracefully."""
        wrapped = {
            "content": [{"type": "image", "data": "..."}],
            "isError": False,
        }
        result = _format_result(wrapped)
        # Falls through to fallback
        assert "content" in result or "isError" in result

    def test_list_result(self):
        """List result delegates to _format_list."""
        result = _format_result([{"session_id": "a"}, {"session_id": "b"}])
        assert "a" in result
        assert "b" in result

    def test_fallback_shows_keys(self):
        """Unknown dict shows keys."""
        result = _format_result({"foo": "bar", "baz": 123})
        assert "foo" in result or "baz" in result


class TestParseSSEResponse:
    """Tests for _parse_sse_response function."""

    def test_valid_sse_response(self):
        """Valid SSE response extracts JSON from data line."""
        sse = 'event: message\ndata: {"result": {"session_id": "test"}}\n\n'
        result = _parse_sse_response(sse)
        assert result == {"result": {"session_id": "test"}}

    def test_multiline_sse_response(self):
        """SSE with multiple data lines uses first valid one."""
        sse = 'event: message\ndata: {"first": true}\nevent: other\ndata: {"second": true}\n\n'
        result = _parse_sse_response(sse)
        assert result == {"first": True}

    def test_empty_response(self):
        """Empty response returns empty dict."""
        result = _parse_sse_response("")
        assert result == {}

    def test_no_data_line(self):
        """Response without data line returns empty dict."""
        result = _parse_sse_response("event: message\n\n")
        assert result == {}

    def test_invalid_json(self):
        """Invalid JSON in data line returns empty dict."""
        result = _parse_sse_response("data: not-valid-json\n\n")
        assert result == {}

    def test_data_prefix_only(self):
        """data: prefix without content returns empty dict."""
        result = _parse_sse_response("data: \n\n")
        assert result == {}


class TestIsHumanReadableId:
    """Tests for _is_human_readable_id function."""

    def test_valid_human_readable_ids(self):
        """Docker-style adjective-noun IDs are human-readable."""
        assert _is_human_readable_id("brave-tiger") is True
        assert _is_human_readable_id("tender-hawk") is True
        assert _is_human_readable_id("happy-falcon") is True

    def test_uuid_not_human_readable(self):
        """UUIDs are not human-readable."""
        assert _is_human_readable_id("b712a0ba-1ee6-4c18-a647-31a785147665") is False

    def test_short_hex_not_human_readable(self):
        """Short hex strings (truncated UUIDs) are not human-readable."""
        assert _is_human_readable_id("5f296cf4") is False
        assert _is_human_readable_id("adb2d408") is False

    def test_anonymous_not_human_readable(self):
        """'anonymous' is not considered human-readable."""
        assert _is_human_readable_id("anonymous") is False

    def test_empty_not_human_readable(self):
        """Empty string is not human-readable."""
        assert _is_human_readable_id("") is False

    def test_single_word_not_human_readable(self):
        """Single word without hyphen is not human-readable."""
        assert _is_human_readable_id("tiger") is False

    def test_numbers_not_human_readable(self):
        """Words with numbers are not human-readable."""
        assert _is_human_readable_id("brave-tiger123") is False
        assert _is_human_readable_id("brave123-tiger") is False

    def test_uppercase_not_human_readable(self):
        """Uppercase words are not human-readable."""
        assert _is_human_readable_id("Brave-Tiger") is False
        assert _is_human_readable_id("BRAVE-TIGER") is False


class TestFormatSessionIdValue:
    """Tests for _format_session_id_value function."""

    def test_human_readable_bold(self):
        """Human-readable IDs are shown bold."""
        result = _format_session_id_value("brave-tiger")
        assert _BOLD in result
        assert "brave-tiger" in result

    def test_uuid_dimmed_truncated(self):
        """Long UUIDs are dimmed and truncated to 8 chars."""
        result = _format_session_id_value("b712a0ba-1ee6-4c18-a647-31a785147665")
        assert _DIM in result
        assert "b712a0ba" in result
        assert "…" in result  # Ellipsis indicates truncation
        assert "1ee6" not in result

    def test_short_id_dimmed_not_truncated(self):
        """Short non-human-readable IDs are dimmed but not truncated."""
        result = _format_session_id_value("abc123")
        assert _DIM in result
        assert "abc123" in result
        assert "…" not in result


class TestGetActiveSessionsMap:
    """Tests for _get_active_sessions_map function."""

    def test_returns_dict(self):
        """Returns a dict (possibly empty)."""
        result = _get_active_sessions_map()
        assert isinstance(result, dict)


class TestInactiveSessionHighlighting:
    """Tests for inactive session highlighting in event results."""

    def test_active_sessions_shown_in_cyan(self):
        """Active sessions are shown in cyan."""
        events = [
            {"id": 1, "session_id": "brave-tiger", "timestamp": "2026-01-01T12:00:00"},
        ]
        # Mock _get_active_sessions_map to return our session as active
        with patch(
            "agent_event_bus.middleware._get_active_sessions_map",
            return_value={"brave-tiger": "brave-tiger"},
        ):
            result = _format_result({"events": events, "next_cursor": "1"})
            assert "brave-tiger" in result
            assert _CYAN in result
            # Should NOT have red for this session
            # Check that brave-tiger appears after CYAN, not after RED
            cyan_pos = result.find(_CYAN)
            red_pos = result.find(_RED)
            tiger_pos = result.find("brave-tiger")
            # Either no red, or tiger appears after cyan before any red
            assert red_pos == -1 or tiger_pos < red_pos or cyan_pos < tiger_pos < red_pos

    def test_inactive_sessions_shown_in_red(self):
        """Inactive sessions are shown in red."""
        events = [
            {"id": 1, "session_id": "stale-falcon", "timestamp": "2026-01-01T12:00:00"},
        ]
        # Mock _get_active_sessions_map to return empty (no active sessions)
        with patch(
            "agent_event_bus.middleware._get_active_sessions_map",
            return_value={},
        ):
            result = _format_result({"events": events, "next_cursor": "1"})
            assert "stale-falcon" in result
            assert _RED in result

    def test_mixed_active_inactive_sessions(self):
        """Active and inactive sessions are colored differently."""
        events = [
            {"id": 1, "session_id": "active-tiger", "timestamp": "2026-01-01T12:00:00"},
            {"id": 2, "session_id": "gone-falcon", "timestamp": "2026-01-01T12:05:00"},
        ]
        # Mock to mark only active-tiger as active
        with patch(
            "agent_event_bus.middleware._get_active_sessions_map",
            return_value={"active-tiger": "active-tiger"},
        ):
            result = _format_result({"events": events, "next_cursor": "2"})
            assert "active-tiger" in result
            assert "gone-falcon" in result
            # Both colors should be present
            assert _CYAN in result
            assert _RED in result

    def test_active_sessions_sorted_first(self):
        """Active sessions appear before inactive sessions in output."""
        events = [
            {"id": 1, "session_id": "zebra-active", "timestamp": "2026-01-01T12:00:00"},
            {"id": 2, "session_id": "alpha-gone", "timestamp": "2026-01-01T12:05:00"},
            {"id": 3, "session_id": "beta-active", "timestamp": "2026-01-01T12:10:00"},
        ]
        # zebra-active and beta-active are active, alpha-gone is not
        # Despite alpha-gone being first alphabetically, active sessions come first
        with patch(
            "agent_event_bus.middleware._get_active_sessions_map",
            return_value={"zebra-active": "zebra-active", "beta-active": "beta-active"},
        ):
            result = _format_result({"events": events, "next_cursor": "3"})
            # Active sessions should appear before inactive
            # Order should be: beta-active, zebra-active, alpha-gone
            beta_pos = result.find("beta-active")
            zebra_pos = result.find("zebra-active")
            alpha_pos = result.find("alpha-gone")
            # Active sessions (beta, zebra) should come before inactive (alpha)
            assert beta_pos < alpha_pos, (
                "Active beta-active should appear before inactive alpha-gone"
            )
            assert zebra_pos < alpha_pos, (
                "Active zebra-active should appear before inactive alpha-gone"
            )
            # Within active, alphabetical order
            assert beta_pos < zebra_pos, (
                "beta-active should appear before zebra-active (alphabetical)"
            )


class TestTailscaleAuthMiddleware:
    """Tests for TailscaleAuthMiddleware."""

    @pytest.fixture
    def mock_app(self):
        """Mock ASGI app that tracks calls."""

        async def app(scope, receive, send):
            app.called = True
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"text/plain")],
                }
            )
            await send(
                {
                    "type": "http.response.body",
                    "body": b"OK",
                    "more_body": False,
                }
            )

        app.called = False
        return app

    @pytest.mark.asyncio
    async def test_allows_request_with_tailscale_header(self, mock_app):
        """Requests with Tailscale-User-Login header are allowed."""
        middleware = TailscaleAuthMiddleware(mock_app)

        scope = {
            "type": "http",
            "path": "/mcp",
            "method": "POST",
            "headers": [(b"tailscale-user-login", b"user@example.com")],
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        responses = []

        async def send(message):
            responses.append(message)

        await middleware(scope, receive, send)

        assert mock_app.called
        assert responses[0]["status"] == 200

    @pytest.mark.asyncio
    async def test_explicit_null_client_does_not_raise(self, mock_app):
        """A unix-socket scope carries client=None, and subscripting the
        .get default raised TypeError here - a 500 on every request, before
        any handler ran. It must fall through to the header check like any
        other untrusted peer instead."""
        middleware = TailscaleAuthMiddleware(mock_app)

        scope = {
            "type": "http",
            "path": "/mcp",
            "method": "POST",
            "client": None,
            "headers": [(b"tailscale-user-login", b"user@example.com")],
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        responses = []

        async def send(message):
            responses.append(message)

        await middleware(scope, receive, send)

        assert mock_app.called
        assert responses[0]["status"] == 200

    @pytest.mark.asyncio
    async def test_explicit_null_headers_does_not_raise(self, mock_app):
        """Sibling of the client=None case: dict(scope.get("headers", []))
        subscript-fails the same way on an explicit headers=None. Both reads
        of the scope use the same defensive form, so neither can be the one
        that 500s."""
        middleware = TailscaleAuthMiddleware(mock_app)

        scope = {
            "type": "http",
            "path": "/mcp",
            "method": "POST",
            "client": ("100.64.0.1", 4321),
            "headers": None,
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        responses = []

        async def send(message):
            responses.append(message)

        await middleware(scope, receive, send)

        # No identity, so a 401 - the point is that it answers rather than raising
        assert not mock_app.called
        assert responses[0]["status"] == 401

    @pytest.mark.asyncio
    async def test_rejects_request_without_tailscale_header(self, mock_app):
        """Requests without Tailscale-User-Login header get 401."""
        middleware = TailscaleAuthMiddleware(mock_app)

        scope = {
            "type": "http",
            "path": "/mcp",
            "method": "POST",
            "headers": [],
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        responses = []

        async def send(message):
            responses.append(message)

        await middleware(scope, receive, send)

        assert not mock_app.called
        assert responses[0]["status"] == 401
        assert b"application/json" in dict(responses[0]["headers"]).values()

    @pytest.mark.asyncio
    async def test_passes_through_non_http_requests(self, mock_app):
        """Non-HTTP requests (websocket, lifespan) pass through."""
        middleware = TailscaleAuthMiddleware(mock_app)

        scope = {
            "type": "lifespan",
        }

        async def receive():
            return {"type": "lifespan.startup"}

        async def send(message):
            pass

        await middleware(scope, receive, send)

        assert mock_app.called

    @pytest.mark.asyncio
    async def test_allows_localhost_without_auth(self, mock_app):
        """Localhost connections bypass auth (127.0.0.1)."""
        middleware = TailscaleAuthMiddleware(mock_app)

        scope = {
            "type": "http",
            "path": "/mcp",
            "method": "POST",
            "headers": [],  # No Tailscale header
            "client": ("127.0.0.1", 12345),
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        responses = []

        async def send(message):
            responses.append(message)

        await middleware(scope, receive, send)

        assert mock_app.called
        assert responses[0]["status"] == 200

    @pytest.mark.asyncio
    async def test_allows_ipv6_localhost_without_auth(self, mock_app):
        """IPv6 localhost connections bypass auth (::1)."""
        middleware = TailscaleAuthMiddleware(mock_app)

        scope = {
            "type": "http",
            "path": "/mcp",
            "method": "POST",
            "headers": [],  # No Tailscale header
            "client": ("::1", 12345),
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        responses = []

        async def send(message):
            responses.append(message)

        await middleware(scope, receive, send)

        assert mock_app.called
        assert responses[0]["status"] == 200

    @pytest.mark.asyncio
    async def test_rejects_non_localhost_without_tailscale(self, mock_app):
        """Non-localhost IPs without Tailscale headers are rejected."""
        middleware = TailscaleAuthMiddleware(mock_app)

        scope = {
            "type": "http",
            "path": "/mcp",
            "method": "POST",
            "headers": [],  # No Tailscale header
            "client": ("192.168.1.100", 12345),  # Non-localhost IP
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        responses = []

        async def send(message):
            responses.append(message)

        await middleware(scope, receive, send)

        assert not mock_app.called
        assert responses[0]["status"] == 401


class TestPublisherLookups:
    def test_each_inactive_publisher_is_looked_up_once(self, monkeypatch):
        """Each lookup opens a SQLite connection."""
        from agent_event_bus import middleware as mw

        lookups = []

        def fake_lookup(session_id):
            lookups.append(session_id)
            return f"name-{session_id}"

        monkeypatch.setattr(mw, "_get_active_sessions_map", lambda: {})
        monkeypatch.setattr(mw, "_lookup_session_display_id", fake_lookup)
        events = [{"id": i, "session_id": "ab"[i % 2]} for i in range(50)]

        line = _format_result({"events": events, "next_cursor": "50"})

        assert sorted(lookups) == ["a", "b"]
        assert "name-a" in line and "name-b" in line


class TestLoggingOffLoop:
    """Request logging hits SQLite (display-id lookups) and the disk-backed
    logger; per the #112 invariant it must run in a worker thread."""

    @pytest.mark.parametrize(
        "body",
        [
            b'{"method": "tools/list"}',
            b'{"method": "initialize"}',
            b'[{"method": "tools/call"}]',
            b"not json",
            b"\xff\xfe",
            b"",
        ],
    )
    def test_other_requests_skip_the_worker_thread(self, monkeypatch, body):
        """They have nothing to log, and a bad body must not raise."""
        import asyncio

        from agent_event_bus import middleware as mw

        logged = []
        monkeypatch.setattr(
            mw.RequestLoggingMiddleware, "_log_tool_call", lambda self, *a: logged.append(a)
        )

        async def fake_app(scope, receive, send):
            await receive()

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            pass

        scope = {"type": "http", "path": "/mcp", "method": "POST", "headers": []}
        asyncio.run(mw.RequestLoggingMiddleware(fake_app)(scope, receive, send))

        assert logged == []

    def test_tool_call_logging_runs_off_the_loop_thread(self, monkeypatch):
        import asyncio
        import json
        import threading

        from agent_event_bus import middleware as mw

        seen = {}

        def fake_lookup(session_id):
            seen["thread"] = threading.current_thread()
            return "brave-trex"

        monkeypatch.setattr(mw, "_lookup_session_display_id", fake_lookup)

        async def fake_app(scope, receive, send):
            await receive()
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send(
                {
                    "type": "http.response.body",
                    "body": b'event: message\ndata: {"result": {}}\n\n',
                    "more_body": False,
                }
            )

        app = mw.RequestLoggingMiddleware(fake_app)
        request_body = json.dumps(
            {
                "method": "tools/call",
                "params": {"name": "get_events", "arguments": {"session_id": "abc-123"}},
            }
        ).encode()

        async def main():
            scope = {"type": "http", "path": "/mcp", "method": "POST"}
            messages = [{"type": "http.request", "body": request_body, "more_body": False}]

            async def receive():
                return messages.pop(0) if messages else {"type": "http.disconnect"}

            async def send(message):
                pass

            await app(scope, receive, send)

        asyncio.run(main())

        # The lookup ran (the log line was built) but not on the loop thread
        assert "thread" in seen
        assert seen["thread"] is not threading.current_thread()
