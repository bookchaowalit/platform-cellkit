"""A write grant alone must not read records: POST and PATCH answer {id, version} without :read."""

from __future__ import annotations

import uuid

import jwt


def workspace(owner) -> uuid.UUID:
    return uuid.UUID(
        jwt.decode(
            owner["Authorization"].split()[1], options={"verify_signature": False}
        )["ws"]
    )


def as_actor(harness, platform, owner, *grants: str) -> dict:
    actor = uuid.uuid4()
    name = harness.cell.name
    platform.grants[actor] = {f"{name}.widget:{g}" for g in grants}
    return harness.token(actor, workspace(owner))


def test_an_empty_patch_does_not_read_the_record_for_a_writer(
    client, owner, harness, platform
):
    made = client.post("/v1/widgets", headers=owner, json={"title": "secret title"})
    assert made.status_code == 201, made.text
    record = made.json()
    writer = as_actor(harness, platform, owner, "write")
    assert client.get(f"/v1/widgets/{record['id']}", headers=writer).status_code in (
        403,
        404,
    )
    answer = client.patch(f"/v1/widgets/{record['id']}", headers=writer, json={})
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"id": record["id"], "version": record["version"]}
    assert "secret title" not in answer.text


def test_a_writer_changes_a_record_and_gets_only_the_new_version(
    client, owner, harness, platform
):
    record = client.post("/v1/widgets", headers=owner, json={"title": "before"}).json()
    writer = as_actor(harness, platform, owner, "write")
    answer = client.patch(
        f"/v1/widgets/{record['id']}", headers=writer, json={"title": "after"}
    )
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"id": record["id"], "version": record["version"] + 1}
    stored = client.get(f"/v1/widgets/{record['id']}", headers=owner).json()
    assert stored["title"] == "after"


def test_a_writer_creates_and_gets_only_id_and_version(
    client, owner, harness, platform
):
    writer = as_actor(harness, platform, owner, "write")
    answer = client.post("/v1/widgets", headers=writer, json={"title": "new"})
    assert answer.status_code == 201, answer.text
    assert set(answer.json()) == {"id", "version"}


def test_a_caller_with_read_and_write_still_gets_the_whole_record(
    client, owner, harness, platform
):
    both = as_actor(harness, platform, owner, "read", "write")
    made = client.post("/v1/widgets", headers=both, json={"title": "full"})
    assert made.status_code == 201, made.text
    assert made.json()["title"] == "full"
    changed = client.patch(
        f"/v1/widgets/{made.json()['id']}", headers=both, json={"title": "full 2"}
    )
    assert changed.json()["title"] == "full 2"


def test_a_read_check_outage_after_the_write_answers_id_and_version(
    client, owner, harness, platform, monkeypatch
):
    record = client.post("/v1/widgets", headers=owner, json={"title": "x"}).json()
    from cellkit.platform import PlatformUnavailable

    real = platform.decide

    def flaky(token, channel, action):
        if action.action.endswith(":read"):
            raise PlatformUnavailable("decide 502")
        return real(token, channel, action)

    monkeypatch.setattr(platform, "decide", flaky)
    answer = client.patch(
        f"/v1/widgets/{record['id']}", headers=owner, json={"title": "y"}
    )
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"id": record["id"], "version": record["version"] + 1}
