# platform-cellkit product contract

## Users and outcome

`bookchaowalit` maintains `platform-cellkit` for engineers who build and operate Solo Empire cells. A team describes its resources in `cell.yaml` so the API, PostgreSQL schema, permissions and optional MCP tools follow one declaration. Teams pin a release and validate their upgrade with the same contract suite they use for their own cell. [Package specification](specs/001-platform-cellkit-package/spec.md) · [Consumer setup](README.md#use-it-in-a-service)

## Ownership and interfaces

The kit is a Python library imported as `cellkit`. Each consuming service owns its `cell.yaml`, domain code, migrations, data, credentials, deployment and upgrade schedule. The release workflow builds a wheel and source archive with SHA-256 checksums from a version tag. A change to the generated SQL, routes or permissions for an existing `cell.yaml` requires a major version. [Package metadata](pyproject.toml) · [Release workflow](.github/workflows/release.yml) · [Version policy](README.md#changing-the-kit)

| Interface | Contract |
| --- | --- |
| `cell.yaml` | Defines resources, fields, validation, permissions and optional graph events and extensions. The kit generates migration and role SQL and registers resource routes and models. [Spec loader](src/cellkit/spec.py) · [SQL generator](src/cellkit/sqlgen.py) |
| `<cell>-api` | Serves `/health` and generated `/v1/<plural>` resource routes for list, stats, reads and writes. Creates support `Idempotency-Key`. Patches accept `expected_version`, which is required for money field changes. Deletes can supply `expected_version` and `expected_etag`. [API](src/cellkit/app.py) · [Resource contract tests](src/cellkit/contract.py) · [Delete tests](tests/kit/test_cellkit_delete_version.py) |
| `<cell>-db` and `<cell>-publish` | The database command applies migrations or provisions a database for the cell. The publisher sweeps due outbox events for its token's workspace to the platform graph and retries failed deliveries with backoff. With `MONITOR_URL` and `HEARTBEAT_TOKEN` set, it reports the sweep result to the uptime service over HTTPS. [Commands](src/cellkit/server.py) · [Publisher tests](tests/kit/test_cellkit_publisher.py) · [Heartbeat tests](tests/kit/test_cellkit_heartbeat.py) |
| Optional `mcp` extra | Exposes resource tools through the cell API. Supported clients can confirm a delete against the record's current version and ETag. `EMPIRE_MCP_CONFIRM=require` refuses clients that cannot show the form. The default `ask` allows them to proceed, and `off` bypasses elicitation. [MCP server](src/cellkit/mcp.py) · [Confirmation tests](tests/kit/test_cellkit_mcp_confirm.py) |
| Optional `kafka` extra | Relays configured outbox events to Kafka and uses workspace-scoped copies to check declared cross-cell references. Consumers can run Ed25519 signature verification in `report` or `enforce` mode. Reference-dependent writes fail closed when the required reference data is unavailable. [Relay](src/cellkit/relay.py) · [Cross-cell tests](tests/finance/test_cross_references.py) · [Signing tests](tests/finance/test_signed_events.py) |

## Authorization and verification

- The bearer token verifier checks the signature, issuer and cell audience. The API calls the platform for authorization and binds queries to the caller's workspace through PostgreSQL row-level security. The contract suite covers denied grants, authorization unavailability, cross-workspace isolation and idempotent creation. [Token verifier](src/cellkit/auth.py) · [SQL policies](src/cellkit/sqlgen.py) · [Resource contract tests](src/cellkit/contract.py)
- `./run-tests.sh` runs the kit suite and the consumer contract against the finance accounts and transactions fixtures. CI uses Python 3.12 and enforces 93% coverage. Each consuming service verifies its own generated SQL and behavior when it changes its pin. [Test runner](run-tests.sh) · [CI workflow](.github/workflows/ci.yml) · [Package acceptance criteria](specs/001-platform-cellkit-package/spec.md#acceptance-criteria)
