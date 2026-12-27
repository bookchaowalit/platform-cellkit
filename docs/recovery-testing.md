# PostgreSQL recovery test

The recovery test creates a synthetic record through a cell's existing API
fixture and captures a PostgreSQL archive while fixture writes are paused. The
source API acknowledges a second record after the archive. The test provisions
roles through the cell's bootstrap in a fresh cluster on a separate private
Unix socket, then restores the archive. It verifies distinct PostgreSQL system
identifiers and the snapshot's rows, migration ledger, and RLS flags. The
recovered API reads the first record and returns 404 for the record written
after the archive. The database role sees no matching row with an unrelated or
unset workspace.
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

| Evidence field | Local measurement |
| --- | --- |
| `recovery_database_ready_seconds` | Simulated incident to cluster startup, role bootstrap, and completed restore |
| `recovery_api_read_seconds` | Simulated incident to the first authenticated read of the recovered record, after comparing the restored snapshot |
| `synthetic_ack_gap_seconds` | Acknowledgement of the recovered record to the simulated incident after the later write |
| `acknowledged_post_snapshot_writes_outside_recovery` | Acknowledged source records after the archive that are absent from the restored API |
| `restore_and_check_seconds` | Local archive, simulated write gap, restore, and acceptance checks |

The acceptance record includes `snapshot_data_loss_rows` relative to the
archive and `separate_destination_cluster`. Hosted branch recovery, role
provisioning, provider retention, hosted network and identity configuration,
and service RPO/RTO require separate evidence.

## Outage drill

`tests/kit/test_outage.py` ([SPEC-007](../specs/007-database-outage/spec.md)) covers the other half: the
database goes away and comes back under a running API. It crashes its own throwaway PostgreSQL without a
checkpoint, ends a session in mid-request, and crashes it again while six clients write. It prints how long
the refusals and the first read after the restart took, and how many acknowledged writes were lost (0).

```sh
python -m pytest -q -s --tb=line tests/kit/test_outage.py
```
