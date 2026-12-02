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
`tests/kit/test_recovery.py`, `tests/kit/recovery_fixture.py`,
`tests/kit/recovery_delivery.py`, and `tests/kit/recovery_graph.py` into
the `tests/` directory of a disposable export of that service's revision.
Install the service's locked development dependencies and use its own fixtures:

```sh
uv sync --frozen --extra dev --python 3.12
.venv/bin/python -m pytest -q -s --tb=line tests/test_recovery.py
```

### Verify authenticated delivery to the Platform Graph

Export the intended `platform-empire` commit alongside the disposable cell
checkout. The test starts a separate, temporary Graph database and applies
the Platform migrations. The restored cell sends through its `HttpPlatform`
client to the real `/v1/graph/events` route using FastAPI's in-process test
transport. The route uses the `tasks_api` database role and signed fixture
tokens. It denies requests with the wrong audience, missing permission, or
a token for another workspace. Each denied request and the authorized retry
must leave the Graph inbox, nodes, and edges unchanged.

```sh
platform_paths="$PLATFORM_EXPORT/src:$PLATFORM_EXPORT/packages/authz"
platform_paths="$platform_paths:$PLATFORM_EXPORT/services/platform:$PLATFORM_EXPORT/services/tasks"
CELLKIT_RECOVERY_GRAPH=1 PYTHONPATH="$platform_paths" \
  .venv/bin/python -m pytest -q -s --tb=line tests/test_recovery.py
```

Record the cell and Platform revisions, table count, pending and delivered
outbox counts, duplicate retries, receiver type, and HTTP denial statuses.
The normal kit suite uses an in-memory receiver and reports it as `fixture`.
The measured time covers the local dump, restore, and acceptance checks. This
exercise uses the existing fixture roles. Hosted branch recovery, role provisioning,
provider retention, hosted network and identity configuration, and service
RPO/RTO require separate evidence.
