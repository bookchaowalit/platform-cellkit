"""The liveness and database readiness contracts against a local PostgreSQL."""

import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import ModuleType

import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from cellkit.app import Context
from cellkit.db import HostedCluster, Names
from cellkit.spec import SpecError, parse
from cellkit.testing import FakePlatform, Harness


@pytest.fixture
def enabled_harness(harness: Harness) -> Harness:
    return replace(harness, cell=replace(harness.cell, database_readiness=True))


def test_database_readiness_is_opt_in(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
    assert client.get("/readyz").status_code == 404


def test_database_readiness_can_be_enabled_in_the_spec() -> None:
    assert parse(
        {"cell": "sample", "resources": {"item": {}}, "database_readiness": True}
    ).database_readiness


@pytest.mark.parametrize("value", ["true", 1, None, []])
def test_database_readiness_requires_a_yaml_boolean(value: object) -> None:
    spec = {
        "cell": "sample",
        "resources": {"item": {"fields": {"title": {"type": "text"}}}},
    }
    with pytest.raises(SpecError, match="database_readiness must be a boolean"):
        parse({**spec, "database_readiness": value})


def test_readyz_uses_the_api_database_without_calling_the_platform(
    enabled_harness: Harness, platform: FakePlatform
) -> None:
    platform.down = True

    with enabled_harness.client(platform) as client:
        response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert response.headers["cache-control"] == "no-store"


def test_database_outage_does_not_change_liveness(
    enabled_harness: Harness, platform: FakePlatform, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RAILWAY_GIT_COMMIT_SHA", "test-commit")
    cluster = enabled_harness.cluster
    disconnected = replace(cluster, socket_dir=cluster.socket_dir / "missing")

    with replace(enabled_harness, cluster=disconnected).client(platform) as client:
        health = client.get("/health")
        response = client.get("/readyz")

    assert health.status_code == 200
    assert health.json() == {"status": "ok", "commit": "test-commit"}
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    assert response.headers["cache-control"] == "no-store"


def test_readyz_rejects_an_outdated_schema(
    enabled_harness: Harness, platform: FakePlatform
) -> None:
    first, *other = enabled_harness.cell.resources
    new_field = replace(first.fields[0], name="pending_migration_column")
    updated = replace(first, fields=(*first.fields, new_field))
    cell = replace(enabled_harness.cell, resources=(updated, *other))

    with replace(enabled_harness, cell=cell).client(platform) as client:
        response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}


def test_readyz_rejects_a_table_without_the_workspace_column(
    enabled_harness: Harness, platform: FakePlatform
) -> None:
    cell = enabled_harness.cell
    table = sql.Identifier(cell.schema, cell.resources[0].table)
    rename = sql.SQL("ALTER TABLE {} RENAME COLUMN {} TO {}")
    here, away = sql.Identifier("workspace_id"), sql.Identifier("workspace_moved")

    with enabled_harness.client(platform) as client:
        assert client.get("/readyz").status_code == 200
        with enabled_harness.cluster.connect("postgres") as conn:
            conn.execute(rename.format(table, here, away))
        try:
            response = client.get("/readyz")
        finally:
            with enabled_harness.cluster.connect("postgres") as conn:
                conn.execute(rename.format(table, away, here))

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}


def test_missing_database_configuration_returns_unavailable(
    enabled_harness: Harness, platform: FakePlatform, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosted = HostedCluster(Names(enabled_harness.cell))
    monkeypatch.setattr(enabled_harness.cluster, "connect", hosted.connect)
    with enabled_harness.client(platform) as client:
        response = client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}


def test_readyz_times_out_while_a_migration_holds_an_exclusive_lock(
    enabled_harness: Harness, platform: FakePlatform
) -> None:
    cell = enabled_harness.cell
    table = sql.Identifier(cell.schema, cell.resources[0].table)
    with enabled_harness.client(platform) as client:
        with (
            ThreadPoolExecutor(max_workers=1) as worker,
            enabled_harness.cluster.connect("postgres") as conn,
        ):
            conn.execute(
                sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(table)
            )
            response = worker.submit(client.get, "/readyz").result(timeout=8)
        assert response.status_code == 503
        assert client.get("/readyz").status_code == 200


def test_an_extension_can_keep_its_own_readiness_route(
    enabled_harness: Harness, platform: FakePlatform, monkeypatch: pytest.MonkeyPatch
) -> None:
    extension = ModuleType("readiness_fixture")

    def register(ctx: Context) -> None:
        @ctx.app.get("/readyz")
        def ready() -> dict[str, str]:
            return {"status": "cell_specific"}

    monkeypatch.setattr(extension, "register", register, raising=False)
    monkeypatch.setitem(sys.modules, extension.__name__, extension)
    cell = replace(enabled_harness.cell, extend=f"{extension.__name__}:register")

    with replace(enabled_harness, cell=cell).client(platform) as client:
        assert client.get("/readyz").json() == {"status": "cell_specific"}
