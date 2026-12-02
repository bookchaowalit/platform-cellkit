"""Synthetic restore acceptance for the CellKit fixture and its consuming cells."""

import json
import os
import time
import uuid
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pgserver
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from recovery_delivery import replay_recovered_outbox
from recovery_fixture import archive_fixture_database, restore_fixture_database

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
            body(resource, {}, n=1),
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
    later_payload = (
        {"name": "After recovery point", "slug": "synthetic-after-recovery"}
        if schema == "habits"
        else {**payload, "title": "After recovery point"}
    )
    return (
        cluster,
        f"{schema}_api",
        table,
        schema,
        payload,
        token(*owner),
        True,
        later_payload,
    )


def _restored_client(request, target, schema, role, owner):
    platform = request.getfixturevalue("platform")
    if isinstance(owner, dict):
        return replace(request.getfixturevalue("harness"), cluster=target).client(
            platform
        )

    _, public = request.getfixturevalue("keys")
    app = import_module(f"solo_{schema}.app")
    auth = import_module(f"solo_{schema}.auth")
    return TestClient(
        app.create_app(
            lambda: target.connect(role),
            auth.TokenVerifier(public, "empire-platform-test"),
            platform,
            publisher_token=lambda: None,
        )
    )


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
    owner = request.getfixturevalue("owner")
    cluster, role, table, plural, payload, headers, emits_events, later_payload = _seed(
        request, owner
    )
    response = client.post(f"/v1/{plural}", headers=headers, json=payload)
    assert response.status_code == 201
    snapshot_ack = time.monotonic()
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
        source_system = source.execute(
            "SELECT system_identifier FROM pg_control_system()"
        ).fetchone()[0]
        started = time.monotonic()
        with archive_fixture_database(source, PG_BIN) as archive:
            assert archive.stat().st_mode & 0o777 == 0o600
            later = client.post(f"/v1/{plural}", headers=headers, json=later_payload)
            assert later.status_code == 201
            later_id = later.json()["id"]
            source_after_gap = _snapshot(source, schema)
            incident_at = time.monotonic()
            with restore_fixture_database(cluster, archive, PG_BIN) as target:
                database_ready = time.monotonic()
                with target.connect("postgres") as restored:
                    target_system = restored.execute(
                        "SELECT system_identifier FROM pg_control_system()"
                    ).fetchone()[0]
                    assert target_system != source_system, (
                        "the cell restore must use a separate PostgreSQL cluster"
                    )
                    snapshot_matches = _snapshot(restored, schema) == snapshot
                    assert snapshot_matches, (
                        "restored rows differ from the committed snapshot"
                    )

                recovered = _restored_client(request, target, schema, role, owner)
                restored_read = recovered.get(
                    f"/v1/{plural}/{record['id']}", headers=headers
                )
                assert restored_read.status_code == 200
                assert str(restored_read.json()["id"]) == str(record["id"])
                api_read_ready = time.monotonic()
                absent = recovered.get(f"/v1/{plural}/{later_id}", headers=headers)
                assert absent.status_code == 404

                with target.connect(role) as api:
                    statement = sql.SQL("SELECT id FROM {} WHERE id = %s").format(
                        relation
                    )
                    assert api.execute(statement, (record["id"],)).fetchone() is None
                    api.execute(
                        "SELECT set_config('app.workspace_id', %s, true)",
                        (str(uuid.uuid4()),),
                    )
                    assert api.execute(statement, (record["id"],)).fetchone() is None
                    api.execute(
                        "SELECT set_config('app.workspace_id', %s, true)",
                        (str(workspace),),
                    )
                    assert str(
                        api.execute(statement, (record["id"],)).fetchone()[0]
                    ) == str(record["id"])
                delivery = replay_recovered_outbox(
                    request.getfixturevalue("monkeypatch"),
                    target,
                    schema,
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
            assert not target.data_dir.parent.exists()
        source_unchanged = _snapshot(source, schema) == source_after_gap
        assert source_unchanged, "restore validation must not mutate its source"
    print(
        json.dumps(
            {
                "schema": schema,
                "tables_compared": len(snapshot),
                "pending_outbox_rows_preserved": pending,
                "snapshot_data_loss_rows": 0,
                "acknowledged_post_snapshot_writes_outside_recovery": 1,
                "separate_destination_cluster": True,
                "recovery_database_ready_seconds": round(
                    database_ready - incident_at, 3
                ),
                "recovery_api_read_seconds": round(api_read_ready - incident_at, 3),
                "synthetic_ack_gap_seconds": round(incident_at - snapshot_ack, 3),
                **delivery,
                "restore_and_check_seconds": round(time.monotonic() - started, 3),
            }
        )
    )


def test_restore_refuses_non_fixture_host():
    source = SimpleNamespace(info=SimpleNamespace(host="localhost"))
    with (
        pytest.raises(ValueError, match="private test fixture"),
        archive_fixture_database(source, PG_BIN),
    ):
        pass


def test_restore_discards_target_after_acceptance_failure(request):
    cluster, *_ = _seed(request, request.getfixturevalue("owner"))
    with (
        cluster.connect("postgres") as source,
        archive_fixture_database(source, PG_BIN) as archive,
    ):
        with (
            pytest.raises(RuntimeError, match="synthetic acceptance failure"),
            restore_fixture_database(cluster, archive, PG_BIN) as target,
        ):
            raise RuntimeError("synthetic acceptance failure")
        assert not target.data_dir.parent.exists()
        assert source.execute("SELECT 1").fetchone() == (1,)
