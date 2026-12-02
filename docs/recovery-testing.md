# PostgreSQL recovery test

The recovery test creates a synthetic record through a cell's existing API
fixture, dumps the disposable PostgreSQL database, and restores it into a
new database on the same private Unix socket. It compares the rows, migration
ledger, and table RLS flags. It checks that the API role can read the record
in its workspace and sees no matching row with an unrelated or unset workspace.
The test counts pending outbox rows for the fixture workspace. The cell spec
determines whether the seeded resource emits graph events.

CellKit runs this test against its sample cell in the normal kit suite.
To run it alone from a CellKit development environment:

```sh
python -m pytest -q -s --tb=line tests/kit/test_recovery.py
```

For Goals, Habits, Decisions, Diary, Learning, or Operating Cycles, copy
`tests/kit/test_recovery.py` and `tests/kit/recovery_fixture.py` into the
`tests/` directory of a disposable export of that service's revision.
Install the service's locked development dependencies and use its own fixtures:

```sh
uv sync --frozen --extra dev --python 3.12
.venv/bin/python -m pytest -q -s --tb=line tests/test_recovery.py
```

Record the service revision, table count, pending outbox count, and result.
The measured time covers the local dump, restore, and acceptance checks. This
exercise uses the existing fixture roles. Hosted branch recovery, role provisioning,
provider retention, event delivery, and service RPO/RTO require separate evidence.
