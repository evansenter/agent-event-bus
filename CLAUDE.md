# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

MCP server for cross-session Claude Code communication. Sessions register, publish events, and poll for updates.

**Related**: [agent-session-analytics](https://github.com/evansenter/agent-session-analytics) shares design patterns.

---

## Naming Conventions

Follow these patterns consistently (aligned with agent-session-analytics):

| Type | Value |
|------|-------|
| Repo | `agent-event-bus` |
| Python package | `agent_event_bus` |
| MCP server name | `agent-event-bus` |
| CLI commands | `agent-event-bus`, `agent-event-bus-cli`, `agent-event-bus-bridge` (supervised on macOS via `make install-bridge`; elsewhere run via `uv run`) |
| Resource URI | `agent-event-bus://guide` |
| Data directory | `~/.claude/contrib/agent-event-bus/` |
| Database | `~/.claude/contrib/agent-event-bus/data.db` |
| Log files | Bus: `agent-event-bus.log` (the Python `FileHandler`, the one `_LOG` moves), `agent-event-bus.err`, plus `agent-event-bus.stdout` - launchd's stdout capture, hardcoded in the plist and therefore the one file no env var relocates. Bridge: `agent-event-bus-bridge.log`, `agent-event-bus-bridge.err` (both launchd captures; launchd APPENDS across restarts, so no file handler of its own is needed. Bridge records go to `.err` - it logs to stderr - while `.log` gets uvicorn access lines) |
| LaunchAgent | `com.evansenter.agent-event-bus.plist`; bridge: `com.evansenter.agent-event-bus-bridge.plist` (separate unit - a bus host need not run a bridge) |
| systemd service | `agent-event-bus.service` |
| Wake spool dir | `~/.claude/contrib/agent-event-bus/wake/` (bridge spool/lock files + `panes.json`/`panes.lock` + `<sid>.busy` turn-state markers (mtime is the freshness signal - aged out by `--busy-ttl`) + `bridge.singleton.lock` - transient; the DB protection below does NOT extend to it. Safe to hand-clear **while no bridge is running** - clearing it under a live bridge orphans its `bridge.singleton.lock` inode, so a second instance acquires a fresh one) |
| Bridge hook-lock dir | `$XDG_RUNTIME_DIR/agent-event-bus-bridge-<uid>/`, else the system temp dir (`$TMPDIR`, or `/tmp` when unset; macOS: per-user `/var/folders/.../T`) - zero-byte, uid-scoped `hook.<hash>.lock` files, machine-scoped so a same-URL double-start refuses regardless of `$HOME`. Create-and-verified private (not adopted). Safe to remove when no bridge is running |

**Environment variables**: `AGENT_EVENT_BUS_*` prefix (e.g., `_DB`, `_LOG`, `_ERR`, `_URL`, `_AUTH_DISABLED`, `_ALLOWED_HOSTS`, `_ICON`, `_TESTING`, `_SESSION_ID`, `_LOG_PEER`; bridge: `_BRIDGE_PORT`, `_BRIDGE_BACKEND`, `_BRIDGE_COOLDOWN`, `_BRIDGE_BUSY_TTL`, `_BRIDGE_SECRET`, `_BRIDGE_HOOK_URL`, `_BRIDGE_BIND`, `_BRIDGE_ALLOWED_HOSTS`, `_WAKE_DIR`; and `_BRIDGE_LOG` / `_BRIDGE_ERR`, which -
unlike every other `_BRIDGE_*` name - are **install-time only**: they are read by
`scripts/install-bridge-launchagent.sh` and baked into the plist, so they must be in
the environment of `make install-bridge` itself. Setting them for a running bridge
does nothing, exactly as with the bus's `_LOG` / `_ERR` pair).
One consulted variable is deliberately outside the prefix: **`CLAUDE_CODE_SESSION_ID`**, which the CLI reads as a session-attribution fallback when `--session-id` and `AGENT_EVENT_BUS_SESSION_ID` are both absent (#137).

---

## VERIFICATION BOUNDARIES

**Host-specific behavior cannot be verified from a dev container. State such
claims as unverified and hand them to the bus host; do not assert them.**

In scope: launchd and systemd semantics (restart, throttling, whether a log
capture appends or truncates), `/health` and anything else about the *running*
supervised bus or bridge, port binding, `tmux`/`zellij` injection, the real
`~/.claude/contrib/agent-event-bus/` tree. A container has no launchd, no bus
process, no multiplexer, and no session on the bus - so a claim about any of
them is a guess with a confident voice.

This is not hypothetical. Both corrections in #141 were exactly this failure:

- launchd was documented as **truncating** its `StandardOutPath` /
  `StandardErrorPath` captures on restart. It appends. The wrong claim had
  propagated into three files and was motivating a follow-up - adding an
  append-mode file handler to the bridge - that would have been pure cost for a
  problem that does not exist. The corrected note now lives in the Log files row
  of the naming table above.
- A `/health` check was written up as reproducible when `registered` is the
  cached result of the *last registration attempt* and is never re-checked
  against the bus. Unloading the bus under a registered bridge leaves `/health`
  still reporting `true`, so the "verification" verified nothing.

Both were disproved by the bus host in minutes. The cost is not the wrong
sentence - it is that documentation asserts with the same voice whether or not
anything was run, so an unverified claim is indistinguishable from a tested one
and gets built on.

**How to write it instead:** name the check, the expected result, and who has to
run it - "unverified from this environment; on the bus host, `kill -9` the
bridge and confirm the `.err` still holds the prior PID's startup lines."
`docs/BRIDGE.md`'s "Verifying supervision" section is the model: it lists the
manual checks precisely because the test suite mocks launchd entirely. Tests
that mock the host verify the caller, never the host's behavior - do not cite a
passing suite as evidence for a claim in this section's scope.

---

## DATABASE PROTECTION

**The database at `~/.claude/contrib/agent-event-bus/data.db` contains irreplaceable event history.**

### NEVER:
- Add code that deletes the database file
- Add `DROP TABLE` or `DELETE FROM` for user data
- Add "reset" or "clear all" functionality

### Safe operations:
- `make uninstall` - Preserves database
- `make install-server` - Idempotent, restarts service automatically
- Schema migrations via `@migration` decorator (increment `SCHEMA_VERSION` when adding)

### WAL mode:
The database runs in WAL mode: `data.db-wal` and `data.db-shm` are **part of
the database**. Never copy or move `data.db` alone (a plain `cp` can silently
miss recently committed events sitting in the WAL) - use `sqlite3 .backup`,
which is WAL-aware and safe against a running server.

### Before schema changes:
```bash
sqlite3 ~/.claude/contrib/agent-event-bus/data.db ".backup $HOME/.claude/contrib/agent-event-bus/data.db.backup-$(date +%Y%m%d-%H%M%S)"
```

## Commands

```bash
make install-server  # Server: runs event bus locally (idempotent, restarts service)
make install-client REMOTE_URL=...  # Client: connects to remote server (idempotent)
make uninstall  # Remove everything (preserves DB)
make dev        # Install with dev dependencies
make check      # Format + lint + test
make restart    # Lightweight service restart (no dependency sync)
make install-bridge    # Supervise the RFC #122 bridge (macOS LaunchAgent, idempotent)
make uninstall-bridge  # Stop supervising it (leaves the bus, DB, and wake/ alone)
./scripts/dev.sh  # Dev mode (foreground, auto-reload)
```

**When to restart**: Code changes to `server.py`, `storage.py`, `helpers.py` require `make install-server` (or `make restart`). `guide.md` is read fresh each request. Dev mode auto-reloads. After `bridge.py` changes, restart the bridge: `make install-bridge` if it is supervised (macOS LaunchAgent, idempotent), else whatever runs `uv run agent-event-bus-bridge`.

## Testing

```bash
make check                                      # Full suite (format + lint + test)
pytest tests/test_server.py -v                  # Single file
pytest tests/test_server.py::TestRegisterSession -v  # Single class
pytest tests/test_server.py::TestRegisterSession::test_register_new_session -v  # Single test
pytest -k "heartbeat" -v                        # Tests matching pattern
```

## Architecture

```
src/agent_event_bus/
├── server.py      # MCP tools and entry point
├── storage.py     # SQLite backend (Session, Event, SQLiteStorage)
├── helpers.py     # Notifications, repo extraction
├── middleware.py  # Request logging → ~/.claude/contrib/agent-event-bus/agent-event-bus.log
├── session_ids.py # Dinosaur-themed display_id generation
├── cli.py         # CLI wrapper for shell scripts
├── wake.py        # Wake-dir contract: pane mapping + turn-state markers.
│                  # Imported by BOTH bridge.py (reader) and cli.py (writer)
│                  # on purpose - a drift between them produces no error,
│                  # only wakes that never happen
├── bridge.py      # Webhook→injection re-awakening bridge (RFC #122, experimental)
└── guide.md       # Usage guide (agent-event-bus://guide resource)

docs/BRIDGE.md     # Bridge operator docs - deliberately NOT in guide.md, which
                   # is served as an MCP resource into every session that reads it
docs/PEER-LOGGING.md  # AGENT_EVENT_BUS_LOG_PEER operator notes (#145). Out of
                      # CLAUDE.md for the same reason: temporary
                      # instrumentation should not cost tokens every session
```

## MCP Tools

`register_session`, `list_sessions`, `list_channels`, `publish_event`, `get_events`, `ack_events`, `unregister_session`, `notify`, `register_webhook`, `list_webhooks`, `set_webhook_active`, `unregister_webhook`

**Usage guide**: `agent-event-bus://guide` resource. Keep it updated when changing APIs.

**Concurrency invariant**: Nothing on the request path may block the event loop (SQLite, subprocess, disk), because that freezes the whole server (#112). Tools are async wrappers that hand their sync `*_impl` body to a worker thread via `_run_sync`; middleware and custom routes use `anyio.to_thread.run_sync`. `GET /health` stays on the loop on purpose: it touches no storage, which is what makes it a test of whether the loop is alive.

### Tool Docstrings

**Keep docstrings minimal** - tool definitions consume tokens in every conversation (~200 tokens per verbose tool). `guide.md` is the canonical reference for detailed documentation; keep it updated with verbose explanations, usage patterns, and examples.

**Include:**
- First-line description (what the tool does)
- Brief `Args:` section (one line per param)
- Non-obvious behavior (e.g., "Auto-refreshes heartbeat")

**Exclude (put in guide.md instead):**
- `Returns:` sections (JSON results are self-documenting)
- Usage examples and patterns
- "Tip:" or "Note:" sections
- Implementation details

**Example:**
```python
@mcp.tool()
def publish_event(event_type: str, payload: str, ...) -> dict:
    """Publish an event. Auto-refreshes heartbeat.

    Args:
        event_type: e.g., 'task_completed', 'help_needed'
        payload: Event message
        session_id: Your session ID
        channel: "all", "session:{id}", "repo:{name}", or "machine:{name}"
    """
```

## API Design

CLI and MCP expose the same functionality:

| CLI | MCP | Pattern |
|-----|-----|---------|
| `register` | `register_session` | Short vs descriptive |
| `sessions` | `list_sessions` | Noun vs verb_noun |
| `events` | `get_events` | Noun vs verb_noun |
| `ack` | `ack_events` | Short vs descriptive |
| `panes set/clear`, `wake-state` | *(none)* | Local filesystem only - see below |

`panes` and `wake-state` are deliberately CLI-only: they write the bridge's
wake dir on the local machine, and an MCP tool for them would let any session
on the bus retarget where another machine's keystrokes get typed.

- CLI: kebab-case args (`--session-id`), short commands
- MCP: snake_case params, descriptive `verb_noun` pattern
- CLI-only: `--timeout`, `--json`, `--exclude-types`

**When modifying API**: Update CLI help, MCP docstrings, and `guide.md` together.

## Design Decisions

- **Polling over push**: MCP is request/response; sessions poll with `get_events(cursor)`
- **Broadcast model**: All sessions see all events; channels are metadata, not filters
- **Session cleanup**: 24-hour timeout + PID liveness checks for local sessions
- **Auto-heartbeat**: `publish_event`, `get_events` and `ack_events` refresh heartbeat (a consumer that only acks would otherwise be swept as stale out from under itself)
- **Peek/ack pairing (#134)**: a bounded consume cannot bound anything under a server-side filter - `min_level` filters the returned view while the cursor advances over the RAW batch behind it, so "consume the N I just saw" advances past a different window than the peek showed. `ack_events(session_id, cursor)` commits an id the caller already holds, so peek and ack name one window by construction. **Peek with `order="asc"`, and only from an unfiltered or `min_level` peek**: under `desc` the batch is the newest slice while `next_cursor` is the tip, so acking it discards the older, never-surfaced backlog; under a `channel`/`event_types`/`correlation_id` filter `next_cursor` is the MATCHED batch max, so acking it buries every lower-id non-match (which is exactly the loss the next-but-one bullet has `get_events` refuse to perform on its own)
- **Cursor auto-tracking**: `get_events(session_id=X)` persists cursor; `resume=True` uses it
- **Non-consuming narrowed reads**: `channel`/`event_types`/`correlation_id` filters never advance the session cursor (their SQL-filtered max would mark non-matching events as seen); `min_level` filters post-bookkeeping and does
- **High-water cursors**: `next_cursor` is the batch MAX id in both orders; feeding it back never re-serves events
- **Deleted sessions fail loudly (#140)**: `get_events` with a soft-deleted `session_id` returns `{"error": "Session deleted", "session_deleted": true, ...}` on *every* read path, not just `resume`. A deleted session's cursor and heartbeat are both frozen, so an empty batch is indistinguishable from "up to date" while the session is also absent from `list_sessions` - the failure was silent on every axis. Ids never registered here stay silent (foreign session ids are a supported way to read the bus)
- **Deleted publishers are flagged, not rejected (#144)**: the write half goes the other way. `publish_event` under a soft-deleted id still stores the event - keeping its original attribution, not re-writing it to `anonymous` - and adds `session_deleted: true` (no `error` key) to the response. A rejected poll costs one empty loop iteration; a rejected publish loses the event, and the common publishers are fire-and-forget hooks with no retry. Same blast radius rule as #140
- **One contract, three dispositions (#144)**: every session-scoped tool answers a deleted id the same way, so a client branches on `session_deleted` rather than on which tool it called. `_deleted_session_notice(session, tool, disposition=...)` shapes the fields once and *derives* the hint from the disposition rather than taking one - there is no way to hand a publisher "or stop polling" or promise an unregister caller something is left to clean up. `refused` (reads: `error` + warn), `flagged` (publish: no `error`, warn), `already_gone` (`unregister_session`: `error`, **no warn** - unregistering is an orphan winding *down*, the one call from a dead session an operator does not need told, and it does not burn the warn-once slot a later poll would use). Before this, unregister reported `"Session not found"` for a row that exists and that the bus itself deleted
- **UUID session IDs**: `session_id` is UUID; `display_id` is human-readable ("brave-trex")
- **Client deduplication**: `(machine, client_id)` enables session resumption
- **Structured payload (RFC #121)**: `payload` stays free-form; optional `title`/`tags`/`correlation_id`/`signal_level` ride alongside (soft validation - warn, never reject)
- **Signal levels (#129)**: lifecycle < info < actionable, derived server-side from event_type (DMs always actionable; explicit `signal_level` wins); filter with `min_level`

## Operations

```bash
# Watch live activity (auto-detects local vs remote bus from MCP config)
make logs

# Force a remote tail (overrides auto-detect)
make logs BUS_HOST=your-server.tailnet.ts.net

# Override database path
AGENT_EVENT_BUS_DB=/path/to/db.sqlite agent-event-bus

# Override log/error file paths — the install scripts substitute these into
# the launchd plist / systemd unit, so they must be in the environment of
# `make install-server` itself. Prefix on the make invocation (or `export`
# them first) — bare shell assignments below will NOT apply at install time.
AGENT_EVENT_BUS_LOG=/path/to/custom.log AGENT_EVENT_BUS_ERR=/path/to/custom.err make install-server

# Dev mode console logging (also turns on peer logging below)
DEV_MODE=1 agent-event-bus

# "Which process is registering?" (#145). Appends the caller's peer to the
# register_session log line, so `lsof -i :PORT` can name the process. Prefer
# it over DEV_MODE for a live diagnosis (DEV_MODE also fires a desktop
# notification per tool call). Lines land in agent-event-bus.log, not the
# console; neither switch reaches the supervised bus (launchd or systemd).
# To disable, UNSET it - `=0` still enables it. Temporary instrumentation -
# full operator notes, label vocabulary and caveats in docs/PEER-LOGGING.md.
AGENT_EVENT_BUS_LOG_PEER=1 agent-event-bus

# Custom notification icon (requires terminal-notifier)
AGENT_EVENT_BUS_ICON=/path/to/icon.png agent-event-bus

# Disable Tailscale auth (for testing/local dev)
AGENT_EVENT_BUS_AUTH_DISABLED=1 agent-event-bus

# Extra names the server answers to. IP addresses, localhost and *.ts.net always
# work; any other Host gets a 421, which blocks DNS rebinding from web pages.
AGENT_EVENT_BUS_ALLOWED_HOSTS=my-server,bus.example.com agent-event-bus

# CLI session attribution (used by hooks). When --session-id is omitted, the
# CLI reads AGENT_EVENT_BUS_SESSION_ID, then falls back to
# CLAUDE_CODE_SESSION_ID (which Claude Code injects into every subprocess it
# spawns). The fallback matters because shell-profile mappings of one to the
# other typically live in an rc file that only INTERACTIVE shells read, so a
# tool-spawned subprocess never runs them and publishes land as "anonymous".
AGENT_EVENT_BUS_SESSION_ID=abc123 agent-event-bus-cli publish ...
```

Notifications: Uses terminal-notifier if installed (`brew install terminal-notifier`), falls back to osascript.

## See Also

- **Usage patterns, event types, channels**: `agent-event-bus://guide` or `src/agent_event_bus/guide.md`
- **Re-awakening bridge (operators)**: `docs/BRIDGE.md`
- **Peer logging / "which process is registering?" (#145)**: `docs/PEER-LOGGING.md`
- **CLI usage**: `agent-event-bus-cli --help`
- **Installation**: `README.md`
