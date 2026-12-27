"""Outage drill: a cell whose PostgreSQL crashes, comes back, or drops a session in mid-request.

Everything runs on a throwaway PostgreSQL behind a private socket, started for this module only:
no hosted database, platform or broker is reached. ``pg_ctl -m immediate`` stops the server without
a checkpoint, as a killed machine would, so the next start replays the write-ahead log.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from cellkit.db import LocalCluster, migrate, pg_bin_dir
from cellkit.testing import FakePlatform, Harness, body

WRITERS = 6


@pytest.fixture
def outage(
    harness: Harness, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Harness]:
    """The cell on its own cluster, so a crash here never touches the shared test database."""
    root = tmp_path_factory.mktemp("o")
    cluster = replace(harness.cluster, data_dir=root / "data", socket_dir=root / "sock")
    cluster.init()
    cluster.start()
    try:
        cluster.bootstrap()
        migrate(cluster)
        cell = replace(harness.cell, database_readiness=True)
        yield replace(harness, cell=cell, cluster=cluster)
    finally:
        cluster.stop()


def crash(cluster: LocalCluster) -> None:
    binary = Path(pg_bin_dir(cluster.names.cell.env)) / "pg_ctl"
    subprocess.run(
        [str(binary), "-D", str(cluster.data_dir), "-m", "immediate", "-w", "stop"],
        check=True,
        capture_output=True,
    )


def quiet_client(cell: Harness, platform: FakePlatform) -> TestClient:
    """Answers like the real server: an unhandled error is a 500, not an exception in the test."""
    client = cell.client(platform)
    client.raise_server_exceptions = False
    client._transport.raise_server_exceptions = False  # type: ignore[attr-defined]
    return client


def wait_for(check: Callable[[], bool], seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("condition was not reached in time")
        time.sleep(0.02)


def test_a_crashed_database_is_a_503_and_the_api_recovers_by_itself(
    outage: Harness, platform: FakePlatform, owner: dict[str, str]
) -> None:
    resource = outage.cell.resources[0]
    path = f"/v1/{resource.plural}"
    client = quiet_client(outage, platform)
    created = client.post(path, headers=owner, json=body(resource, {}))
    assert created.status_code == 201
    record = f"{path}/{created.json()['id']}"

    crash(outage.cluster)
    late = {**owner, "Idempotency-Key": uuid.uuid4().hex}
    late_body = body(resource, {}, n=1)
    asked = time.monotonic()
    answers = [
        client.get(record, headers=owner),
        client.get(path, headers=owner),
        client.post(path, headers=late, json=late_body),
    ]
    refused_in = time.monotonic() - asked
    assert [a.status_code for a in answers] == [503, 503, 503]
    assert all(a.json() == {"detail": {"error": "unavailable"}} for a in answers)
    assert client.get("/health").status_code == 200, (
        "liveness must not restart a healthy process"
    )
    assert client.get("/readyz").status_code == 503

    restarted = time.monotonic()
    outage.cluster.start()
    assert client.get(record, headers=owner).json() == created.json()
    recovered_in = time.monotonic() - restarted
    assert client.get("/readyz").status_code == 200
    retried = client.post(path, headers=late, json=late_body)
    assert retried.status_code == 201
    print(
        json.dumps(
            {
                "drill": "database_crash",
                "three_refusals_seconds": round(refused_in, 3),
                "recovered_read_seconds": round(recovered_in, 3),
            }
        )
    )


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_a_session_lost_in_mid_request_is_a_503_not_a_500(
    outage: Harness, platform: FakePlatform, owner: dict[str, str], method: str
) -> None:
    resource = outage.cell.resources[0]
    path = f"/v1/{resource.plural}"
    client = quiet_client(outage, platform)
    api_role = outage.cell.role("api")
    waiting = "SELECT pid FROM pg_stat_activity WHERE usename = %s AND wait_event_type = 'Lock'"
    table = sql.Identifier(outage.cell.schema, resource.table)
    headers = (
        {**owner, "Idempotency-Key": uuid.uuid4().hex} if method == "POST" else owner
    )
    payload = body(resource, {}) if method == "POST" else None

    def send():
        return client.request(method, path, headers=headers, json=payload)

    with (
        ThreadPoolExecutor(max_workers=1) as worker,
        outage.cluster.connect("postgres") as holder,
    ):
        holder.execute(sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(table))
        request = worker.submit(send)
        wait_for(lambda: bool(outage.superuser(waiting, (api_role,))))
        outage.superuser(
            f"SELECT pg_terminate_backend(pid) FROM ({waiting}) w", (api_role,)
        )
        response = request.result(timeout=10)
    assert response.status_code == 503
    assert response.json() == {"detail": {"error": "unavailable"}}
    again = send()
    assert again.status_code == (201 if method == "POST" else 200)
    assert outage.superuser(
        sql.SQL("SELECT count(*) FROM {}").format(table).as_string()
    ) == [(1 if method == "POST" else 0,)]


def test_acknowledged_writes_survive_a_crash_and_retries_do_not_repeat_them(
    outage: Harness, platform: FakePlatform, owner: dict[str, str]
) -> None:
    resource = outage.cell.resources[0]
    path = f"/v1/{resource.plural}"
    acknowledged: dict[str, int] = {}
    unknown: list[tuple[str, dict]] = []
    odd: list[int] = []
    guard = threading.Lock()
    down = threading.Event()

    def writer(_: int) -> None:
        client = quiet_client(outage, platform)
        while not down.is_set():
            key, payload = uuid.uuid4().hex, body(resource, {})
            answer = client.post(
                path, headers={**owner, "Idempotency-Key": key}, json=payload
            )
            with guard:
                if answer.status_code == 201:
                    acknowledged[key] = answer.json()["id"]
                else:
                    unknown.append((key, payload))
                    if answer.status_code != 503:
                        odd.append(answer.status_code)

    with ThreadPoolExecutor(max_workers=WRITERS) as pool:
        running = [pool.submit(writer, n) for n in range(WRITERS)]
        try:
            wait_for(lambda: len(acknowledged) >= 30, 30)
            crash(outage.cluster)
            wait_for(lambda: len(unknown) >= WRITERS)
        finally:
            down.set()
        for one in running:
            one.result(timeout=20)
    assert not odd, f"a write during the crash answered {sorted(set(odd))}, not 503"

    outage.cluster.start()
    rows = (
        sql.SQL("SELECT id FROM {}")
        .format(sql.Identifier(outage.cell.schema, resource.table))
        .as_string()
    )
    before_retry = {row[0] for row in outage.superuser(rows)}
    lost = set(acknowledged.values()) - before_retry
    assert not lost, f"{len(lost)} acknowledged writes are gone after the crash"

    client = quiet_client(outage, platform)
    for key, payload in unknown:
        answer = client.post(
            path, headers={**owner, "Idempotency-Key": key}, json=payload
        )
        assert answer.status_code == 201
    after = len(outage.superuser(rows))
    print(
        json.dumps(
            {
                "drill": "crash_during_writes",
                "acknowledged": len(acknowledged),
                "acknowledged_lost": len(lost),
                "unanswered": len(unknown),
                "rows_after_retry": after,
            }
        )
    )
    assert after == len(acknowledged) + len(unknown), "a retry made a second record"
