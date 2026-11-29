"""SPEC-004: the publisher reports each run to the uptime Worker."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

import pytest

from cellkit import heartbeat, server

MONITOR = {"MONITOR_URL": "https://monitor.test/", "HEARTBEAT_TOKEN": "hb"}


class Recorder:
    def __init__(self, fail: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail = fail

    def __call__(self, request: urllib.request.Request, timeout: float) -> Any:
        if self.fail:
            raise self.fail
        self.calls.append(
            {
                "url": request.full_url,
                "auth": request.get_header("Authorization"),
                "agent": request.get_header("User-agent"),
                "body": json.loads(request.data),  # type: ignore[arg-type]
                "timeout": timeout,
            }
        )

        class Resp:
            def __enter__(self) -> Resp:
                return self

            def __exit__(self, *a: object) -> bool:
                return False

        return Resp()


def test_post_sends_job_body_token_agent_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rec = Recorder()
    monkeypatch.setattr(heartbeat, "_open", rec)
    heartbeat.post("goals-publisher", False, ["publish"], MONITOR)
    assert rec.calls == [
        {
            "url": "https://monitor.test/heartbeat/goals-publisher",
            "auth": "Bearer hb",
            "agent": "platform-cellkit-heartbeat",
            "body": {"ok": False, "failed": ["publish"]},
            "timeout": 15.0,
        }
    ]


def test_post_does_nothing_without_config_or_over_plain_http(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rec = Recorder()
    monkeypatch.setattr(heartbeat, "_open", rec)
    heartbeat.post("j", True, [], {})
    heartbeat.post("j", True, [], {"MONITOR_URL": "https://m.test"})
    heartbeat.post(
        "j", True, [], {"MONITOR_URL": "http://m.test", "HEARTBEAT_TOKEN": "hb"}
    )
    heartbeat.post("j", True, [], {"MONITOR_URL": "m.test", "HEARTBEAT_TOKEN": "hb"})
    assert rec.calls == []
    assert "heartbeat.refused" in capsys.readouterr().err


def test_post_never_raises(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        heartbeat, "_open", Recorder(fail=urllib.error.URLError("down"))
    )
    heartbeat.post("j", True, [], MONITOR)
    monkeypatch.setattr(heartbeat, "_open", Recorder(fail=RuntimeError("bug")))
    heartbeat.post("j", True, [], MONITOR)
    assert capsys.readouterr().err.count("heartbeat.failed") == 2


def test_no_redirects() -> None:
    req = urllib.request.Request("https://monitor.test/heartbeat/j")
    assert (
        heartbeat._NoRedirect().redirect_request(
            req, None, 302, "Found", {}, "https://evil.test/"
        )
        is None
    )  # type: ignore[arg-type]


class FakeCell:
    name = "goals"


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bool, list[str]]]:
    calls: list[tuple[str, bool, list[str]]] = []
    monkeypatch.setattr(server, "cell", lambda: FakeCell())
    monkeypatch.setattr(
        heartbeat,
        "post",
        lambda job, ok, failed, env=None: calls.append((job, ok, failed)),
    )
    return calls


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ((0, []), ("goals-publisher", True, [])),
        ((1, ["publish"]), ("goals-publisher", False, ["publish"])),
        ((2, ["config"]), ("goals-publisher", False, ["config"])),
    ],
)
def test_publish_reports_its_outcome(
    monkeypatch: pytest.MonkeyPatch,
    sent: list[Any],
    result: tuple[int, list[str]],
    expected: tuple[str, bool, list[str]],
) -> None:
    monkeypatch.setattr(server, "_publish", lambda spec, argv: result)
    assert server.publish([]) == result[0]
    assert sent == [expected]


def test_publish_crash_reports_and_reraises(
    monkeypatch: pytest.MonkeyPatch, sent: list[Any]
) -> None:
    def boom(spec: Any, argv: Any) -> Any:
        raise ValueError("not json")

    monkeypatch.setattr(server, "_publish", boom)
    with pytest.raises(ValueError, match="not json"):
        server.publish([])
    assert sent == [("goals-publisher", False, ["crash"])]


def test_publish_missing_config_returns_2(
    monkeypatch: pytest.MonkeyPatch, sent: list[Any]
) -> None:
    class Spec:
        name = "goals"
        env = "GOALS"

    monkeypatch.setattr(server, "cell", lambda: Spec())
    monkeypatch.delenv("GOALS_PUBLISHER_TOKEN", raising=False)
    monkeypatch.delenv("EMPIRE_PLATFORM_URL", raising=False)
    assert server.publish([]) == 2
    assert sent == [("goals-publisher", False, ["config"])]
