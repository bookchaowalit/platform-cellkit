"""Exercise the real publisher against a local receiver after a fixture restore."""

from __future__ import annotations

import os
from contextlib import nullcontext
from functools import partial
from importlib import import_module

from psycopg import sql
from recovery_graph import graph_http_fixture


class _LostAcknowledgement:
    def __init__(self, ingest):
        self.ingest = ingest
        self.events = []
        self.outcomes = []
        self.accepted = set()

    def publish(self, token, event):
        event_id = event["id"]
        first = not self.events
        if self.ingest is not None:
            outcome = self.ingest(token, event)
        else:
            outcome = "duplicate" if event_id in self.accepted else "applied"
        self.events.append(event)
        self.outcomes.append(outcome)
        self.accepted.add(event_id)
        if first:
            raise ConnectionError("synthetic acknowledgement loss after commit")
        return outcome


def replay_recovered_outbox(
    monkeypatch, cluster, database, schema, workspace, headers, pending
):
    """Force one ack loss, make the retry due, and check stable delivery and cleanup."""
    custom_publisher = schema in {"habits", "decisions"}
    package = f"solo_{schema}" if custom_publisher else "cellkit"
    module = import_module(f"{package}.publisher")
    publish = module.publish_pending
    if not custom_publisher:
        publish = partial(module.publish_pending, schema=schema)
    monkeypatch.setattr(module, "capture", lambda _exc: None)
    token = headers["Authorization"].removeprefix("Bearer ")
    use_graph = pending > 0 and os.environ.get("CELLKIT_RECOVERY_GRAPH") == "1"
    graph_scope = nullcontext((None, None, token, {}))
    if use_graph:
        http_platform = import_module(f"{package}.platform").HttpPlatform
        graph_scope = graph_http_fixture(workspace, schema, http_platform)

    def sweep(receiver, bearer):
        with cluster.connect(f"{schema}_publisher", database) as conn:
            return publish(conn, platform=receiver, token=bearer)

    outbox = sql.Identifier(schema, "outbox")
    with graph_scope as (ingest, snapshot, bearer, denials):
        receiver = _LostAcknowledgement(ingest)
        if pending == 0:
            assert sweep(receiver, bearer) == {"published": 0, "failed": 0}
            assert receiver.events == []
            return {"outbox_delivered": 0, "duplicate_retries": 0, "receiver": "unused"}

        assert sweep(receiver, bearer) == {"published": pending - 1, "failed": 1}
        assert len(receiver.accepted) == pending
        assert "duplicate" not in receiver.outcomes
        assert sweep(receiver, bearer) == {"published": 0, "failed": 0}
        first_event = receiver.events[0]
        before_retry = snapshot() if snapshot is not None else None
        if before_retry is not None:
            assert len(before_retry["inbox"]) == pending
            assert before_retry["nodes"]

        with cluster.connect("postgres", database) as admin:
            assert admin.execute(
                sql.SQL(
                    "SELECT attempts, last_error, published_at IS NULL FROM {} WHERE id = %s"
                ).format(outbox),
                (first_event["id"],),
            ).fetchone() == (1, "ConnectionError", True)
            admin.execute(
                sql.SQL("UPDATE {} SET next_attempt_at = now() WHERE id = %s").format(
                    outbox
                ),
                (first_event["id"],),
            )

        assert sweep(receiver, bearer) == {"published": 1, "failed": 0}
        assert receiver.events[-1] == first_event
        assert len(receiver.events) == pending + 1
        assert len(receiver.accepted) == pending
        assert receiver.outcomes[-1] == "duplicate"
        assert sweep(receiver, bearer) == {"published": 0, "failed": 0}
        if snapshot is not None:
            assert snapshot() == before_retry
        with cluster.connect("postgres", database) as admin:
            assert admin.execute(
                sql.SQL(
                    "SELECT count(*) FROM {} WHERE workspace_id = %s AND published_at IS NULL"
                ).format(outbox),
                (workspace,),
            ).fetchone() == (0,)
        return {
            "outbox_delivered": pending,
            "duplicate_retries": 1,
            "receiver": "platform-http" if use_graph else "fixture",
            "http_denials": denials,
        }
