"""1.3.0: DELETE ?expected_version= refuses to remove a record that changed since it was read."""

from __future__ import annotations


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
