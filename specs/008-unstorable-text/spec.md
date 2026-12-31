# SPEC-008 Text the database cannot hold

PostgreSQL `text` and `jsonb` hold neither a NUL character (`\u0000`) nor a lone surrogate (`\ud800`, half of an emoji pair). Such text reached the driver and the API answered 500. Nothing was stored, only the answer was wrong. It is an invalid value like any other: 422.

| ID | Acceptance | Evidence |
| --- | --- | --- |
| AC-01 | `POST` and `PATCH` refuse it in a text field and in every key and value of a JSON field, nested ones too, with a 422 that names the field. The record stays as it was. | `tests/kit/test_unstorable_text.py` |
| AC-02 | A list or `/stats` filter on a text or currency field refuses it with 422 `invalid_value`. | `tests/kit/test_unstorable_text.py`, and the contract test on `finance-transactions` |
| AC-03 | `Idempotency-Key` refuses it with 422 `invalid_value`, also on an import, before anything is reserved or sent to the platform. | `tests/kit/test_unstorable_text.py` |
| AC-04 | A 422 for any other reason stays a 422 when the refused input holds a lone surrogate; the answer shows it as its escape. | `tests/kit/test_unstorable_text.py` |
| AC-05 | Whole pairs (emoji) and other control characters are stored as sent. Generated SQL, routes and the OpenAPI schema do not change. A caller without a valid token still gets 401. | `tests/kit/test_unstorable_text.py` |
| AC-06 | Every cell proves AC-01 to AC-03 for its own resources. | `cellkit.contract.test_text_the_database_cannot_hold_is_refused` |

Not covered: routes a cell adds with `extend` declare their own fields. They can use `cellkit.app.storable` as a pydantic validator. JSON nested several hundred levels deep still answers 500, with or without such text: that is another limit.
