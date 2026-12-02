# PostgreSQL recovery test

The recovery test creates a synthetic record through a cell's existing API
fixture, dumps the disposable PostgreSQL database, and restores it into a
new database on the same private Unix socket. It compares the rows, migration
ledger, and table RLS flags. It checks that the API role can read the record
in its workspace and sees no matching row with an unrelated or unset workspace.
The test counts pending outbox rows for the fixture workspace. The cell spec
determines whether the seeded resource emits graph events.
It runs the restored cell's publisher, simulates a lost acknowledgement after
one event is received, and then makes that retry due. It checks the retry
keeps the same event envelope, drains the pending rows, and stops sending
after acknowledgement. A resource with an empty outbox sends no events.

CellKit runs this test against its sample cell in the normal kit suite.
To run it alone from a CellKit development environment:

```sh
python -m pytest -q -s --tb=line tests/kit/test_recovery.py
```

For Goals, Habits, Decisions, Diary, Learning, or Operating Cycles, copy
`tests/kit/test_recovery.py`, `tests/kit/recovery_fixture.py`, and
`tests/kit/recovery_delivery.py` into the
`tests/` directory of a disposable export of that service's revision.
Install the service's locked development dependencies and use its own fixtures:

```sh
uv sync --frozen --extra dev --python 3.12
.venv/bin/python -m pytest -q -s --tb=line tests/test_recovery.py
```

### Verify deduplication with the Platform Graph

Export the intended `platform-empire` commit alongside the disposable cell
checkout. The test starts a separate, temporary Graph database, applies the
Platform migrations, and uses `GraphConsumer` with its fixture `graph_api`
role. The duplicate must leave the Graph inbox, nodes, and edges unchanged.

```sh
CELLKIT_RECOVERY_GRAPH=1 \
  PYTHONPATH="$PLATFORM_EXPORT/src:$PLATFORM_EXPORT/services/graph" \
  .venv/bin/python -m pytest -q -s --tb=line tests/test_recovery.py
```

Record the cell and Graph revisions, table count, pending and delivered
outbox counts, duplicate retries, and receiver type. The normal kit suite
uses an in-memory receiver and reports it as `fixture`.
The measured time covers the local dump, restore, and acceptance checks. This
exercise uses the existing fixture roles. Hosted branch recovery, role provisioning,
provider retention, transport and authentication in staging, and service
RPO/RTO require separate evidence.
