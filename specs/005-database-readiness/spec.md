# SPEC-005 Database readiness

The built-in `/health` route reports process liveness and the deployed commit. An operator can opt a cell into a separate database readiness check when configuring deployment gates and monitors.

| ID | Acceptance | Evidence |
| --- | --- | --- |
| AC-01 | `database_readiness: true` exposes `GET /readyz`. Existing specs keep their routes. A cell extension can supply its own readiness route. | `tests/kit/test_cellkit_readiness.py` |
| AC-02 | A ready cell returns 200 and `{"status":"ready"}` after querying its expected resource columns with the runtime database role. The probe reads zero rows and does not call the authorization platform. | `tests/kit/test_cellkit_readiness.py` |
| AC-03 | Unavailable connections, missing configuration, incomplete schema, or a timed-out query return 503 and `{"status":"not_ready"}`. The response carries `Cache-Control: no-store` and exposes only the status. `/health` still reports process liveness. | `tests/kit/test_cellkit_readiness.py` |
| AC-04 | The API entry point gives the readiness connection a five-second connection timeout and the probe sets a two-second PostgreSQL statement timeout. Normal request connections keep their existing settings. | `tests/kit/test_cellkit_server.py` and `tests/kit/test_cellkit_readiness.py` |

This check covers the cell database and its readable resource schema. Authorization, broker and user journey checks use separate monitors. Consumer rollout requires a published wheel and a recorded decision to use the endpoint for that service.

For an offline consumer test, run `gh workflow run ci.yml --ref <ref> -f build_package=true`. Download the package artifact for that run and verify the wheel with `sha256sum --check SHA256SUMS` before installing it into the consumer's test environment.
