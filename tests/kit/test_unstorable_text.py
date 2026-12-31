"""specs/008-unstorable-text: text PostgreSQL cannot hold is a 422, never a 500."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from cellkit.app import coerce, storable
from cellkit.spec import Field

NUL, HALF = "a\x00b", "a\ud800b"
BAD = pytest.mark.parametrize("bad", [NUL, HALF], ids=["nul", "surrogate"])


@pytest.fixture
def api(harness, platform) -> TestClient:
    """Shows a crash as the 500 a caller gets, instead of raising it in the test."""
    return TestClient(harness.client(platform).app, raise_server_exceptions=False)


def send(api: TestClient, headers: dict[str, str], doc: Any, path: str = "") -> Any:
    # json.dumps writes \u0000 and \ud800 as escapes, the way they arrive from a caller.
    call = api.patch if path else api.post
    return call(
        f"/v1/widgets{path}",
        content=json.dumps(doc),
        headers={**headers, "content-type": "application/json"},
    )


@BAD
@pytest.mark.parametrize(
    "make",
    [
        lambda bad: {"title": bad},
        lambda bad: {"code": bad},
        lambda bad: {"meta": {"k": bad}},
        lambda bad: {"meta": {bad: 1}},
        lambda bad: {"meta": {"k": [{"n": {bad: [1]}}]}},
        lambda bad: {"tags": ["fine", [bad]]},
    ],
    ids=["text", "optional text", "json value", "json key", "json nested", "json list"],
)
def test_a_field_with_unstorable_text_is_refused(api, owner, bad, make):
    field = next(iter(make(bad)))
    record = send(api, owner, {"title": "ok"}).json()
    for answer in (
        send(api, owner, {"title": "ok", **make(bad)}),
        send(api, owner, make(bad), f"/{record['id']}"),
    ):
        assert answer.status_code == 422, answer.text
        assert answer.json()["detail"][0]["loc"][:2] == ["body", field]
    after = api.get(f"/v1/widgets/{record['id']}", headers=owner).json()
    assert after == record


@pytest.mark.parametrize(
    "doc",
    [
        {"title": "x", "status": HALF},
        {"title": "x", "starts_on": HALF},
        {"title": "x", "quantity": HALF},
        {"title": "x", "quantity": {HALF: HALF}},
        {"title": "x", HALF: 1},
        HALF,
    ],
    ids=["enum", "date", "int", "object", "unknown field", "whole body"],
)
def test_a_refusal_can_show_a_lone_surrogate(api, owner, doc):
    answer = send(api, owner, doc)
    assert answer.status_code == 422, answer.text
    assert "a\\ud800b" in str(answer.json()["detail"]).replace("\\\\", "\\")


@BAD
@pytest.mark.parametrize("kind", ["text", "currency"])
def test_a_filter_value_with_unstorable_text_is_refused(kind, bad):
    # The mini cell filters on enums only; cellkit.contract asks the API with finance-transactions.
    with pytest.raises(HTTPException) as refused:
        coerce(Field("code", kind), bad, "code")
    assert refused.value.status_code == 422
    assert refused.value.detail == {"error": "invalid_value", "fields": ["code"]}


@pytest.mark.parametrize("extra", [{}, {"legacy_id": 4242}], ids=["create", "import"])
def test_an_idempotency_key_with_nul_is_refused(api, owner, platform, extra):
    answer = api.post(
        "/v1/widgets",
        json={"title": "ok", **extra},
        headers={**owner, "Idempotency-Key": "abcdefgh\x00"},
    )
    assert answer.status_code == 422, answer.text
    assert answer.json()["detail"]["fields"] == ["Idempotency-Key"]
    assert platform.executions == {}


def test_a_caller_without_a_token_still_gets_401(api):
    assert send(api, {}, {"title": NUL}).status_code == 401


def test_emoji_and_other_control_characters_are_stored_as_sent(api, owner):
    doc = {
        "title": "ก\U0001f600\t\n\x01\x7f\ufffe",
        "meta": {"\U0001f600": ["\\u0000 as plain text"]},
    }
    created = send(api, owner, doc)
    assert created.status_code == 201, created.text
    assert {k: created.json()[k] for k in doc} == doc


def test_deeply_nested_json_is_checked_without_recursion():
    deep: Any = "fine"
    for _ in range(50_000):
        deep = [deep]
    assert storable(deep) is deep
    with pytest.raises(ValueError, match="NUL"):
        storable([deep, NUL])
