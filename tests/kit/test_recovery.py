"""Synthetic restore acceptance for the CellKit fixture and its consuming cells."""

import json
import os
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pgserver
import pytest
from psycopg import sql
from recovery_delivery import replay_recovered_outbox
from recovery_fixture import restore_fixture_database

PG_BIN = Path(pgserver.__file__).parent / "pginstall" / "bin"


def _seed(request, owner):
    if isinstance(owner, dict):
        from cellkit.testing import body

        harness = request.getfixturevalue("harness")
        resource = harness.cell.resources[0]
        return (
            harness.cluster,
            harness.cell.role("api"),
            resource.table,
            resource.plural,
            body(resource, {}),
            owner,
            resource.graph is not None,
        )

    cluster = request.getfixturevalue("cluster")
    token = request.getfixturevalue("token")
    with cluster.connect("postgres") as conn:
        schema = conn.info.dbname
    payload = {
        "habits": {"name": "Recovery practice", "slug": "synthetic-recovery"},
        "decisions": {
            "title": "Recovery practice",
            "decision": "Use a synthetic fixture",
        },
    }[schema]
    table = {"habits": "habits", "decisions": "records"}[schema]
    return cluster, f"{schema}_api", table, schema, payload, token(*owner), True


def _snapshot(conn, schema):
    tables = conn.execute(
        "SELECT n.nspname, c.relname, c.relrowsecurity, c.relforcerowsecurity "
        "FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE c.relkind IN ('r', 'p') AND "
        "(n.nspname=%s OR (n.nspname='public' AND c.relname='schema_migrations')) "
        "ORDER BY 1, 2",
        (schema,),
    ).fetchall()
    return {
        (namespace, table, rls, forced): conn.execute(
            sql.SQL("SELECT to_jsonb(t)::text FROM {} t ORDER BY 1").format(
                sql.Identifier(namespace, table)
            )
        ).fetchall()
        for namespace, table, rls, forced in tables
    }


def test_fixture_database_recovers(request):
    client = request.getfixturevalue("client")
    cluster, role, table, plural, payload, headers, emits_events = _seed(
        request, request.getfixturevalue("owner")
    )
    response = client.post(f"/v1/{plural}", headers=headers, json=payload)
    assert response.status_code == 201
    record = response.json()

    with cluster.connect("postgres") as source:
        schema = source.info.dbname
        relation = sql.Identifier(schema, table)
        workspace = source.execute(
            sql.SQL("SELECT workspace_id FROM {} WHERE id = %s").format(relation),
            (record["id"],),
        ).fetchone()[0]
        pending = source.execute(
            sql.SQL(
                "SELECT count(*) FROM {} WHERE workspace_id = %s AND published_at IS NULL"
            ).format(sql.Identifier(schema, "outbox")),
            (workspace,),
        ).fetchone()[0]
        assert bool(pending) is emits_events
        snapshot = _snapshot(source, schema)
        assert (schema, table, True, True) in snapshot
        started = time.monotonic()
        with restore_fixture_database(source, PG_BIN) as target:
            with cluster.connect("postgres", target) as restored:
                assert _snapshot(restored, schema) == snapshot
            with cluster.connect(role, target) as api:
                statement = sql.SQL("SELECT id FROM {} WHERE id = %s").format(relation)
                assert api.execute(statement, (record["id"],)).fetchone() is None
                api.execute(
                    "SELECT set_config('app.workspace_id', %s, true)",
                    (str(uuid.uuid4()),),
                )
                assert api.execute(statement, (record["id"],)).fetchone() is None
                api.execute(
                    "SELECT set_config('app.workspace_id', %s, true)", (str(workspace),)
                )
                assert str(
                    api.execute(statement, (record["id"],)).fetchone()[0]
                ) == str(record["id"])
            delivery = replay_recovered_outbox(
                request.getfixturevalue("monkeypatch"),
                cluster,
                target,
                schema,
                workspace,
                headers,
                pending,
            )
            if pending and os.environ.get("CELLKIT_RECOVERY_GRAPH") == "1":
                assert delivery["receiver"] == "platform-http"
                assert delivery["http_denials"] == {
                    "audience": 401,
                    "permission": 403,
                    "workspace": 403,
                }
        assert (
            source.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (target,)
            ).fetchone()
            is None
        )
        assert _snapshot(source, schema) == snapshot
    print(
        json.dumps(
            {
                "schema": schema,
                "tables_compared": len(snapshot),
                "pending_outbox_rows_preserved": pending,
                "snapshot_data_loss_rows": 0,
                **delivery,
                "restore_and_check_seconds": round(time.monotonic() - started, 3),
            }
        )
    )


def test_restore_refuses_non_fixture_host():
    source = SimpleNamespace(info=SimpleNamespace(host="localhost"))
    with (
        pytest.raises(ValueError, match="private test fixture"),
        restore_fixture_database(source, PG_BIN),
    ):
        pass


def test_restore_discards_target_after_acceptance_failure(request):
    cluster, *_ = _seed(request, request.getfixturevalue("owner"))
    with cluster.connect("postgres") as source:
        with (
            pytest.raises(RuntimeError, match="synthetic acceptance failure"),
            restore_fixture_database(source, PG_BIN) as target,
        ):
            raise RuntimeError("synthetic acceptance failure")
        assert (
            source.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (target,)
            ).fetchone()
            is None
        )
