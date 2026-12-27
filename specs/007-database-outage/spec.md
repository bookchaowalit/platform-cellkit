# SPEC-007 Database outage

A cell keeps one connection per request and no pool, so it should ride out a database crash or restart without help. The outage drill proves it on a throwaway PostgreSQL that only the test can reach.

| ID | Acceptance | Evidence |
| --- | --- | --- |
| AC-01 | While the database is down, reads and writes answer 503 `{"error": "unavailable"}`, `/health` stays 200 and `/readyz` is 503. | `tests/kit/test_outage.py` |
| AC-02 | When the database is back, the same API process serves the earlier record with no restart. | `tests/kit/test_outage.py` |
| AC-03 | A session lost in the middle of a request answers the same 503, not a 500, and the error still reaches Sentry. Other database errors stay errors. | `tests/kit/test_outage.py` |
| AC-04 | Every acknowledged write is there after a crash without a checkpoint. A retry with the same `Idempotency-Key` makes one record. | `tests/kit/test_outage.py` |

A 503 to a write does not say whether it was committed: the session may end after the commit and before the answer. Callers repeat a write with the same `Idempotency-Key`.

The drill does not measure Neon, Railway or the network between them. Hosted recovery times need their own evidence.
