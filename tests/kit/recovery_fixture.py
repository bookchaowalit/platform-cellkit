"""Restore support for disposable PostgreSQL test fixtures."""

from __future__ import annotations

import os
import subprocess
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql


@contextmanager
def restore_fixture_database(
    source: psycopg.Connection[Any], binaries: Path
) -> Iterator[str]:
    """Dump a synthetic fixture and restore it to a new database in the same test cluster."""
    socket_dir = Path(source.info.host)
    root = socket_dir.parent
    if (
        not socket_dir.is_absolute()
        or socket_dir.name != "sock"
        or root.parent.resolve() != Path(tempfile.gettempdir()).resolve()
        or socket_dir != socket_dir.resolve()
        or not socket_dir.is_dir()
        or root.stat().st_uid != os.getuid()
        or root.stat().st_mode & 0o077
        or source.info.user != "postgres"
    ):
        raise ValueError("recovery requires a private test fixture")
    settings = source.execute(
        "SELECT current_setting('data_directory'), current_setting('listen_addresses'), "
        "pg_get_userbyid(datdba) FROM pg_database WHERE datname = current_database()"
    ).fetchone()
    if settings is None or settings[:2] != (str(root / "data"), ""):
        raise ValueError("recovery requires a private test fixture with TCP disabled")

    env = {
        "PGHOST": str(socket_dir),
        "PGPORT": str(source.info.port),
        "PGUSER": "postgres",
        "PGCONNECT_TIMEOUT": "5",
    }

    def run(tool: str, *args: str) -> None:
        result = subprocess.run(
            [str(binaries / tool), "--no-password", *args],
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

    target = f"recovery_{uuid.uuid4().hex}"
    with tempfile.TemporaryDirectory(prefix="cell-restore-") as tmp:
        archive = str(Path(tmp) / "fixture.dump")
        run(
            "pg_dump",
            "--format=custom",
            "--file",
            archive,
            "--dbname",
            source.info.dbname,
        )
        with psycopg.connect(
            host=str(socket_dir),
            port=source.info.port,
            user="postgres",
            dbname="postgres",
            connect_timeout=5,
            autocommit=True,
        ) as admin:
            admin.execute(
                sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0").format(
                    sql.Identifier(target), sql.Identifier(settings[2])
                )
            )
            try:
                run(
                    "pg_restore",
                    "--exit-on-error",
                    "--single-transaction",
                    "--dbname",
                    target,
                    archive,
                )
                yield target
            finally:
                admin.execute(
                    sql.SQL("DROP DATABASE {}").format(sql.Identifier(target))
                )
