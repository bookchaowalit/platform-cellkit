# platform-cellkit

The toolkit every Solo Empire cell is built with. A cell's `cell.yaml` drives its migration and
role SQL, FastAPI routes and models, permissions, graph events, outbox relay, cross-cell
references, database tool and MCP server.

**This is a library, not a service.** Each microservice keeps its own repository, `cell.yaml`,
service code, Neon database and Railway deploy, and pins one release of this package. Nothing here
runs on its own, holds service code or data, or merges services together.

## Use it in a service

```toml
# pyproject.toml
dependencies = [
    "platform-cellkit[mcp] @ https://github.com/bookchaowalit/platform-cellkit/releases/download/v1.1.6/platform_cellkit-1.1.6-py3-none-any.whl",
]
# add [kafka] for cells that relay their outbox or check cross-cell references (finance)

[project.scripts]
<cell>-api = "cellkit.server:api"
<cell>-publish = "cellkit.server:run_publish"
<cell>-db = "cellkit.server:run_db"
<cell>-mcp = "cellkit.mcp:main"
```

Then `uv lock`; the lock records the wheel's sha256. The import name stays `cellkit`. A service's
tests keep using the kit's fixtures and contract suite:

```python
# tests/conftest.py
from cellkit.testing import client, harness, owner, platform  # noqa: F401

# tests/test_contract.py
from cellkit.contract import *
```

## Opt-in `cell.yaml` keys

| key | what it does |
|---|---|
| `extend: module:function` | adds custom FastAPI routes |
| `mcp_extend: module:function` | adds custom MCP tools (`cellkit.mcp.Extension`) |
| `extra_roles: [relay]` | login roles beyond api and publisher |
| `database_readiness: true` | exposes `GET /readyz` for deployment checks and the weekly check; it wakes a sleeping database, so uptime monitors stay on `/health` |
| field `pattern: ^...$` | anchored regex, enforced by the API and a CHECK constraint |
| field `references: <cell>.<resource>` | cross-cell reference (SPEC-006, needs `[kafka]`) |
| resource `catalog: {in-domain: {field, map, default}}` | platform-empire SPEC-002: on create and when `field` changes, an outbox set event (`<cell>.<resource>.linked`, `mode: replace`, `targets: [empire:platform:domain:<slug>]`, `set_version` = the row's version); `serves-value` works the same with value slugs. Needs `graph:` |

Signed events (SPEC-002, `specs/002-signed-events`): `<CELL>_EVENT_SIGNING_KEY` on the producer;
`<CELL>_EVENT_KEYS` and `<CELL>_EVENT_SIGNATURES=off|report|enforce` on consumers.

Confirm before delete (SPEC-003, `specs/003-mcp-confirm`): every MCP `delete` tool, and an
extension tool added with `ext.add(..., confirm=True, confirm_message=fn)`, asks the person through MCP form
elicitation before it calls the API. `EMPIRE_MCP_CONFIRM=ask` (default) skips the question for a
client that cannot show a form, `require` refuses that client, `off` never asks.

`GET /health` reports process liveness and the deployed commit. When enabled,
`GET /readyz` returns 200 if the API database role can query the expected resource
columns and 503 if the database or schema is unavailable. The probe fetches no
records and calls no other service. The stock API entry point gives the readiness
connection a five-second connection timeout. The probe uses a two-second
PostgreSQL statement timeout. See [SPEC-005](specs/005-database-readiness/spec.md).

To bound the API request drain on `SIGTERM`, set `CELL_GRACEFUL_SHUTDOWN_SECONDS`
to an integer from 1 to 300. Set the host's termination allowance longer than
the Uvicorn timeout. The stock API keeps Uvicorn's default when the setting is
absent. See [SPEC-006](specs/006-api-graceful-shutdown/spec.md).

## Changing the kit

1. Spec first (`specs/NNN-<slug>/spec.md`, ADR-0004), red test, then the change.
2. `./run-tests.sh` runs the mini cell and both finance fixtures; CI gates coverage.
   See the [PostgreSQL recovery test](docs/recovery-testing.md) for the restore drill.
3. Bump `version` in `pyproject.toml` and `__version__` in `src/cellkit/__init__.py`, tag
   `vX.Y.Z`; the release workflow attaches the wheel. Never replace a published release.
4. Bump the pin in each service on its own schedule; a service is never forced to upgrade.

Semantic versioning: a change that alters generated SQL, routes or permissions for an existing
`cell.yaml` is a major version.

CellKit records fixture applicability in JUnit evidence. Core requires a passing case of the
same test implementation before it accounts for a resource-specific omission. See the
[fixture applicability spec](specs/006-fixture-applicability/spec.md) for the report fields.
