# Finding orphaned sessions

For whoever runs the bus host: finding clients that keep polling or publishing
under a session the bus has deleted. How deleted sessions behave for clients is
in the usage guide (`src/agent_event_bus/guide.md`, "Deleted sessions").

List the deleted sessions:

```sql
SELECT display_id, last_cursor, deleted_at FROM sessions WHERE deleted_at IS NOT NULL;
```

Then grep the server log for those `display_id`s. The request log prefixes
every call with the caller's name, so an orphaned poller's rejections read:

```
[grand-bison] get_events(order=asc, limit=20, resume=true) → ERROR: Session deleted
[grand-bison] publish_event(...) → event #4211 [all] from deleted grand-bison
```

Recent hits mean the client is still running. The server also logs one
`WARNING` naming the session the first time it polls, and one the first time it
publishes, after a restart.

Events published after a deletion are also queryable directly:

```sql
SELECT s.id, s.display_id, COUNT(e.id) AS events_after_deletion
FROM sessions s
JOIN events e ON e.session_id = s.id
             AND e.timestamp > s.deleted_at
             AND e.event_type != 'session_unregistered'
WHERE s.deleted_at IS NOT NULL
GROUP BY s.id;
```

The `session_unregistered` exclusion is what makes this query readable:
`unregister_session` soft-deletes the session *first* and then writes its
bookkeeping event under the same id, so without it every session that ever
exited cleanly comes back with `events_after_deletion = 1` and the actual
orphan is buried among them. (That event is written straight to storage, so it
is never itself flagged.) Sessions swept by the heartbeat timeout write no
event at all, and so appear here only for real post-deletion publishes. The
exclusion is keyed on `event_type`, so a genuine post-deletion publish that
happens to *be* a `session_unregistered` event hides here too — the right
trade for a detection query, but worth knowing before the output surprises you.

Group by `s.id`, not `display_id`: display names are drawn at random with no
uniqueness constraint, so two sessions on a long-lived host can share one
(~50% odds by the sixtieth session). Grouping on the name would sum their
counts into a single row and leave you unable to tell one orphan publishing
three times from three sessions publishing once.
