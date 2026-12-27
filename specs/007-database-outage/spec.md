# SPEC-007 Database outage

A cell keeps one connection per request and no pool, so it should ride out a database crash or restart without help. The outage drill proves it on a throwaway PostgreSQL that only the test can reach.

| ID | Acceptance | Evidence |
| --- | --- | --- |
| AC-01 | While the database is down, reads and writes answer 503 `{"error": "unavailable"}` (a delete that first asks for references from other cells: 503 `references_unavailable`), `/health` stays 200 and `/readyz` is 503. | `tests/kit/test_outage.py` |
| AC-02 | When the database is back, the same API process serves the earlier record with no restart. | `tests/kit/test_outage.py` |
| AC-03 | A session lost in the middle of a request, or ended by the server because the transaction sat idle, answers the same 503, not a 500, and the error still reaches Sentry. A link that drops during the clean-up does not change a finished answer. Other database errors stay errors. | `tests/kit/test_outage.py` |
| AC-04 | Every acknowledged write is there after a crash without a checkpoint. A create retried with the same `Idempotency-Key` makes one record, also when the first one was committed and only its answer was lost. | `tests/kit/test_outage.py` |

A 503 to a write does not say whether it was committed: the session may end after the commit and before the answer. Callers repeat a create with the same `Idempotency-Key`. `PATCH` and `DELETE` take no such key: send the first request with the `expected_version` (`PATCH`) or `expected_etag` (`DELETE`) that was read before it, and repeat it with that same value. A `version_conflict` then means that the record has moved on, by the first request or by somebody else: read it and decide again.

The drill does not measure Neon, Railway or the network between them. Hosted recovery times need their own evidence.
