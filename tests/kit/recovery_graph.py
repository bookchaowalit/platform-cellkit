"""Run the Platform event endpoint against a disposable Graph database."""

from __future__ import annotations

import tempfile
import uuid
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg import sql


def _seed_publisher(conn, workspace, slug, permission):
    owner, publisher, role, delegation = (uuid.uuid4() for _ in range(4))
    conn.execute("SELECT set_config('app.workspace_id', %s, true)", (str(workspace),))
    conn.execute(
        "INSERT INTO platform.identities (id, kind, display_name) "
        "VALUES (%s, 'human', 'Fixture owner'), (%s, 'automation', 'Fixture publisher')",
        (owner, publisher),
    )
    conn.execute(
        "INSERT INTO platform.workspaces (id, slug, name, owner_identity_id) "
        "VALUES (%s, %s, 'Restore fixture', %s)",
        (workspace, slug, owner),
    )
    conn.execute(
        "INSERT INTO platform.memberships (workspace_id, identity_id) VALUES (%s, %s), (%s, %s)",
        (workspace, owner, workspace, publisher),
    )
    conn.execute(
        "INSERT INTO platform.roles (id, workspace_id, name) VALUES (%s, %s, 'owner')",
        (role, workspace),
    )
    conn.execute(
        "INSERT INTO platform.role_permissions (workspace_id, role_id, permission) VALUES (%s, %s, %s)",
        (workspace, role, permission),
    )
    conn.execute(
        "INSERT INTO platform.membership_roles (workspace_id, identity_id, role_id) VALUES (%s, %s, %s)",
        (workspace, owner, role),
    )
    conn.execute(
        "INSERT INTO platform.delegations (id, workspace_id, grantor_identity_id, grantee_identity_id, scopes, expires_at) "
        "VALUES (%s, %s, %s, %s, %s::platform.permission[], now() + interval '1 hour')",
        (delegation, workspace, owner, publisher, [permission]),
    )
    return {"sub": publisher, "ws": workspace, "delegation": delegation, "obo": owner}


@contextmanager
def graph_http_fixture(workspace, schema, http_platform):
    devdb = import_module("empire_platform.devdb")
    devtoken = import_module("empire_platform.devtoken")
    routes = import_module("platform_api.routes")
    verifier = import_module("tasks_api.auth").TokenVerifier
    issuer = "restore-fixture"
    with tempfile.TemporaryDirectory(prefix="recovery-http-") as tmp:
        root = Path(tmp)
        cluster = devdb.Cluster(root / "data", root / "sock")
        cluster.init()
        cluster.start()
        try:
            devdb.bootstrap(cluster)
            devdb.migrate(cluster)
            permission = f"graph.{schema}:write"
            with cluster.connect("postgres") as conn:
                publisher = _seed_publisher(
                    conn, workspace, "restore-fixture", permission
                )
                other = _seed_publisher(conn, uuid.uuid4(), "other-fixture", permission)

            private, public = devtoken.key_pair(root / "keys")
            token = devtoken.mint(
                private, **publisher, issuer=issuer, audience="graph-api"
            )
            rejected = {
                "audience": devtoken.mint(
                    private, **publisher, issuer=issuer, audience="platform-api"
                ),
                "permission": devtoken.mint(
                    private,
                    sub=publisher["sub"],
                    ws=workspace,
                    issuer=issuer,
                    audience="graph-api",
                ),
                "workspace": devtoken.mint(
                    private, **other, issuer=issuer, audience="graph-api"
                ),
            }
            app = FastAPI()
            routes.register(
                app,
                connect_platform=lambda: cluster.connect("tasks_api"),
                platform_verifier=verifier(public, issuer, audience="platform-api"),
                graph_verifier=verifier(public, issuer, audience="graph-api"),
            )

            def snapshot():
                with cluster.connect("postgres") as conn:
                    return {
                        table: conn.execute(
                            sql.SQL(
                                "SELECT to_jsonb(t)::text FROM {} t ORDER BY 1"
                            ).format(sql.Identifier("graph", table))
                        ).fetchall()
                        for table in ("inbox", "nodes", "edges")
                    }

            with TestClient(app, base_url="http://localhost") as client:
                sender = http_platform("http://localhost", client=client)
                denials = {}

                def publish(bearer, event):
                    if not denials:
                        before = snapshot()
                        for check, rejected_token in rejected.items():
                            response = client.post(
                                "/v1/graph/events",
                                json=event,
                                headers={"Authorization": f"Bearer {rejected_token}"},
                            )
                            denials[check] = response.status_code
                            assert snapshot() == before
                    return sender.publish(bearer, event)

                yield publish, snapshot, token, denials
        finally:
            cluster.stop()
