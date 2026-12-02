"""Restore support for disposable PostgreSQL test fixtures."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import psycopg


def _private_fixture_socket(conn: psycopg.Connection[Any]) -> Path:
    socket_dir = Path(conn.info.host)
    root = socket_dir.parent
    if (
        not socket_dir.is_absolute()
        or socket_dir.name != "sock"
        or root.parent.resolve() != Path(tempfile.gettempdir()).resolve()
        or socket_dir != socket_dir.resolve()
        or not socket_dir.is_dir()
        or root.stat().st_uid != os.getuid()
        or root.stat().st_mode & 0o077
        or conn.info.user != "postgres"
    ):
        raise ValueError("recovery requires a private test fixture")
    settings = conn.execute(
        "SELECT current_setting('data_directory'), current_setting('listen_addresses')"
    ).fetchone()
    if settings != (str(root / "data"), ""):
        raise ValueError("recovery requires a private test fixture with TCP disabled")
    return socket_dir


def _run_fixture_tool(
    conn: psycopg.Connection[Any],
    socket_dir: Path,
    binaries: Path,
    tool: str,
    *args: str,
) -> None:
    env = {
        "PGHOST": str(socket_dir),
        "PGPORT": str(conn.info.port),
        "PGUSER": "postgres",
        "PGCONNECT_TIMEOUT": "5",
    }
    result = subprocess.run(
        [str(binaries / tool), "--no-password", "--dbname", conn.info.dbname, *args],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=30,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            f"{tool} failed in the local restore drill (exit {result.returncode})"
        )


@contextmanager
def archive_fixture_database(
    source: psycopg.Connection[Any], binaries: Path
) -> Iterator[Path]:
    """Capture the synthetic database; keep the archive in a private scratch directory."""
    socket_dir = _private_fixture_socket(source)
    with tempfile.TemporaryDirectory(prefix="cell-restore-") as tmp:
        archive = Path(tmp) / "fixture.dump"
        archive.touch(mode=0o600, exist_ok=False)
        _run_fixture_tool(
            source,
            socket_dir,
            binaries,
            "pg_dump",
            "--format=custom",
            "--file",
            str(archive),
        )
        yield archive


@contextmanager
def restore_fixture_database(cluster, archive: Path, binaries: Path):
    """Build a fresh cluster with the same cell's role bootstrap, then restore the archive."""
    with tempfile.TemporaryDirectory(prefix="cell-target-") as tmp:
        root = Path(tmp)
        target = replace(cluster, data_dir=root / "data", socket_dir=root / "sock")
        target.init()
        try:
            target.start()
            target.bootstrap()
            with target.connect("postgres") as restored:
                _run_fixture_tool(
                    restored,
                    _private_fixture_socket(restored),
                    binaries,
                    "pg_restore",
                    "--exit-on-error",
                    "--single-transaction",
                    str(archive),
                )
            yield target
        finally:
            target.stop()
