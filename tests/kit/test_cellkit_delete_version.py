"""1.3.0: DELETE ?expected_version= refuses to remove a record that changed since it was read."""

from __future__ import annotations

import jwt


def make(client, owner, title: str) -> dict:
    made = client.post("/v1/widgets", headers=owner, json={"title": title})
    assert made.status_code == 201, made.text
    return made.json()


def test_a_stale_expected_version_keeps_the_record(client, owner):
    record = make(client, owner, "dv-stale")
    changed = client.patch(
        f"/v1/widgets/{record['id']}", headers=owner, json={"quantity": 7}
    ).json()
    refused = client.delete(
        f"/v1/widgets/{record['id']}",
        headers=owner,
        params={"expected_version": record["version"]},
    )
    assert refused.status_code == 409
    assert refused.json()["detail"] == {
        "error": "version_conflict",
        "version": changed["version"],
    }
    assert client.get(f"/v1/widgets/{record['id']}", headers=owner).status_code == 200


def test_the_current_expected_version_deletes(client, owner):
    record = make(client, owner, "dv-current")
    gone = client.delete(
        f"/v1/widgets/{record['id']}",
        headers=owner,
        params={"expected_version": record["version"]},
    )
    assert gone.status_code == 204
    assert client.get(f"/v1/widgets/{record['id']}", headers=owner).status_code == 404


def test_without_expected_version_delete_is_unchanged(client, owner):
    record = make(client, owner, "dv-none")
    assert (
        client.delete(f"/v1/widgets/{record['id']}", headers=owner).status_code == 204
    )


def test_expected_version_must_be_positive(client, owner):
    record = make(client, owner, "dv-zero")
    bad = client.delete(
        f"/v1/widgets/{record['id']}", headers=owner, params={"expected_version": 0}
    )
    assert bad.status_code == 422
    assert client.get(f"/v1/widgets/{record['id']}", headers=owner).status_code == 200


# --- 2.0.0: delete preflight (checked with :delete) and expected_etag ----------------------------


def preflight(client, headers, record_id: int, plural: str = "widgets"):
    return client.get(f"/v1/{plural}/{record_id}/delete-preflight", headers=headers)


def test_the_preflight_names_version_and_an_etag_that_follows_the_content(
    client, owner
):
    record = make(client, owner, "dp-etag")
    first = preflight(client, owner, record["id"])
    assert first.status_code == 200, first.text
    body = first.json()
    assert set(body) == {"id", "version", "etag"}
    assert (body["id"], body["version"]) == (record["id"], record["version"])
    assert len(body["etag"]) == 64
    assert set(body["etag"]) <= set("0123456789abcdef")
    assert preflight(client, owner, record["id"]).json() == body  # stable
    client.patch(f"/v1/widgets/{record['id']}", headers=owner, json={"quantity": 3})
    assert preflight(client, owner, record["id"]).json()["etag"] != body["etag"]


def test_a_stale_etag_keeps_the_record_and_the_current_one_deletes(client, owner):
    record = make(client, owner, "dp-delete")
    bound = preflight(client, owner, record["id"]).json()
    stale = client.delete(
        f"/v1/widgets/{record['id']}",
        headers=owner,
        params={"expected_version": bound["version"], "expected_etag": "0" * 64},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"] == {
        "error": "version_conflict",
        "version": bound["version"],
    }
    gone = client.delete(
        f"/v1/widgets/{record['id']}",
        headers=owner,
        params={"expected_version": bound["version"], "expected_etag": bound["etag"]},
    )
    assert gone.status_code == 204
    assert preflight(client, owner, record["id"]).status_code == 404


def test_a_malformed_etag_is_refused(client, owner):
    record = make(client, owner, "dp-bad")
    for bad in ("ab", "AB" * 32, "g" * 64):
        refused = client.delete(
            f"/v1/widgets/{record['id']}",
            headers=owner,
            params={"expected_etag": bad},
        )
        assert refused.status_code == 422, bad
    assert client.get(f"/v1/widgets/{record['id']}", headers=owner).status_code == 200


def test_the_preflight_needs_delete_not_read(client, owner, harness, platform):
    import uuid

    record = make(client, owner, "dp-grant")
    ws = jwt.decode(
        owner["Authorization"].split()[1], options={"verify_signature": False}
    )["ws"]
    name = harness.cell.name
    deleter, reader = uuid.uuid4(), uuid.uuid4()
    platform.grants[deleter] = {f"{name}.widget:delete"}
    platform.grants[reader] = {f"{name}.widget:read"}
    as_deleter = harness.token(deleter, uuid.UUID(ws))
    as_reader = harness.token(reader, uuid.UUID(ws))
    assert (
        client.get(f"/v1/widgets/{record['id']}", headers=as_deleter).status_code == 404
    )
    allowed = preflight(client, as_deleter, record["id"])
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["version"] == record["version"]
    assert preflight(client, as_reader, record["id"]).status_code == 403


def test_a_reimport_without_graph_does_not_match_the_old_etag(client, owner):
    """A resource without graph restarts at version 1 on a re-import; the etag still tells them apart."""
    widget = make(client, owner, "dp-parent")
    first = client.post(
        "/v1/parts",
        headers=owner,
        json={"name": "first", "widget_id": widget["id"], "legacy_id": 4242},
    )
    assert first.status_code == 201, first.text
    bound = preflight(client, owner, 4242, "parts").json()
    assert client.delete("/v1/parts/4242", headers=owner).status_code == 204
    again = client.post(
        "/v1/parts",
        headers=owner,
        json={"name": "second", "widget_id": widget["id"], "legacy_id": 4242},
    )
    assert again.status_code == 201, again.text
    assert again.json()["version"] == bound["version"]  # the gap: same id, same version
    refused = client.delete(
        "/v1/parts/4242",
        headers=owner,
        params={"expected_version": bound["version"], "expected_etag": bound["etag"]},
    )
    assert refused.status_code == 409
    assert client.get("/v1/parts/4242", headers=owner).json()["name"] == "second"


def test_the_etag_is_the_same_in_any_session_timezone():
    from datetime import UTC, datetime, timedelta, timezone

    from cellkit.app import row_etag

    instant = datetime(2026, 11, 29, 3, 0, tzinfo=UTC)
    bangkok = instant.astimezone(timezone(timedelta(hours=7)))
    assert row_etag({"id": 1, "at": instant}, "7") == row_etag(
        {"id": 1, "at": bangkok}, "7"
    )
    assert row_etag({"id": 1, "at": instant}, "7") != row_etag(
        {"id": 1, "at": instant + timedelta(seconds=1)}, "7"
    )
    assert row_etag({"id": 1}, "7") != row_etag({"id": 1}, "8")  # another write


def test_a_restore_with_identical_values_does_not_match_the_old_etag(client, owner):
    """Codex review of 2.0.0: a restore from the same legacy data (same values and timestamps)."""
    widget = make(client, owner, "dp-restore")
    sent = {
        "name": "same",
        "widget_id": widget["id"],
        "legacy_id": 4343,
        "created_at": "2020-01-02T03:04:05+00:00",
        "updated_at": "2020-01-02T03:04:05+00:00",
    }
    assert client.post("/v1/parts", headers=owner, json=sent).status_code == 201
    bound = preflight(client, owner, 4343, "parts").json()
    assert client.delete("/v1/parts/4343", headers=owner).status_code == 204
    again = client.post("/v1/parts", headers=owner, json=sent)
    assert again.status_code == 201, again.text
    refused = client.delete(
        "/v1/parts/4343",
        headers=owner,
        params={"expected_version": bound["version"], "expected_etag": bound["etag"]},
    )
    assert refused.status_code == 409
    assert client.get("/v1/parts/4343", headers=owner).status_code == 200


def test_the_etag_of_an_instant_at_the_edge_of_the_calendar():
    """Codex review of 2.0.0: 9999-12-31 23:59-05 is year 10000 in UTC; the etag must not overflow."""
    from datetime import datetime, timedelta, timezone

    from cellkit.app import row_etag

    late = datetime(9999, 12, 31, 23, 59, tzinfo=timezone(timedelta(hours=-5)))
    early = datetime(1, 1, 1, 0, 30, tzinfo=timezone(timedelta(hours=7)))
    assert len(row_etag({"id": 1, "at": late}, "7")) == 64
    assert len(row_etag({"id": 1, "at": early}, "7")) == 64
    assert row_etag({"id": 1, "at": late}, "7") != row_etag(
        {"id": 1, "at": late - timedelta(microseconds=1)}, "7"
    )
