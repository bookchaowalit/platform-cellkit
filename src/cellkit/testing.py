"""Test support for cells: a throwaway PostgreSQL, a fake platform, token minting and sample records.

A cell's ``tests/conftest.py`` imports the fixtures from here; the contract
tests in ``cellkit.contract`` then run against that cell's own spec, so every
generated cell proves CRUD, authorization, isolation, idempotency, imports and
the outbox for each of its resources.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any, NoReturn

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from cellkit.app import create_app
from cellkit.auth import TokenVerifier
from cellkit.db import LocalCluster, Names, migrate
from cellkit.platform import Action, Denied, PlatformUnavailable
from cellkit.spec import NUMERIC, Cell, Field, Resource, load

ISSUER = "empire-platform-test"


class FixtureRequirement(StrEnum):
    """Capabilities a resource or cell spec may omit."""

    LOCAL_REFERENCE = "local_reference"
    OTHER_RESOURCE_REFERENCE = "other_resource_reference"
    CROSS_CELL_REFERENCE = "cross_cell_reference"
    OUTGOING_CROSS_CELL_REFERENCE = "outgoing_cross_cell_reference"
    INCOMING_CROSS_CELL_REFERENCE = "incoming_cross_cell_reference"
    GRAPH_EVENTS = "graph_events"
    RANGE = "range_fields"
    DATE_OR_TIMESTAMP = "date_or_timestamp"
    UNBOUNDED_INT_OR_REAL = "unbounded_int_or_real"
    EXACT_AMOUNT = "money_or_decimal_field"
    MONEY = "money_field"
    CURRENCY = "currency_field"


def skip_fixture(
    record_property: Callable[[str, str], None], requirement: FixtureRequirement
) -> NoReturn:
    """Record why an otherwise applicable contract cannot run against this spec."""
    record_property("cellkit.not_applicable", requirement.value)
    pytest.skip(f"fixture requires {requirement.value}")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Keep one implementation identity when a contract is imported by several suites."""
    for item in items:
        if isinstance(item, pytest.Function):
            fn = item.function
            evidence = ("cellkit.test_function", f"{fn.__module__}.{fn.__qualname__}")
            if evidence not in item.user_properties:
                item.user_properties.append(evidence)


@dataclass
class FakePlatform:
    """Grants by actor; records every call like the real platform would."""

    grants: dict[uuid.UUID, set[str]] = field(default_factory=dict)
    down: bool = False
    executions: dict[uuid.UUID, dict[str, Any]] = field(default_factory=dict)
    keys: dict[str, uuid.UUID] = field(default_factory=dict)
    published: list[dict[str, Any]] = field(default_factory=list)
    fail_publish: bool = False
    lose_finish: bool = False

    @staticmethod
    def _actor(token: str) -> uuid.UUID:
        # nosemgrep: python.jwt.security.unverified-jwt-decode.unverified-jwt-decode -- test fake platform reads the subject of tokens the tests minted themselves
        return uuid.UUID(jwt.decode(token, options={"verify_signature": False})["sub"])

    def decide(self, token: str, channel: str, action: Action) -> bool:
        if self.down:
            raise PlatformUnavailable("down")
        return action.action in self.grants.get(self._actor(token), set())

    def begin(self, token, channel, action, idempotency_key, correlation_id, also=None):
        if self.down:
            raise PlatformUnavailable("down")
        if idempotency_key and idempotency_key in self.keys:
            execution = self.keys[idempotency_key]
            return execution, True, self.executions[execution]["status"]
        for needed in [action.action, *(also or [])]:
            if not self.decide(
                token, channel, Action(needed, action.resource_type, action.resource_id)
            ):
                raise Denied(403, "deny", "no_permission")
        execution = uuid.uuid4()
        self.executions[execution] = {
            "permission": action.action,
            "bound_to": action.resource_id,
            "status": "running",
            "actor": self._actor(token),
        }
        if idempotency_key:
            self.keys[idempotency_key] = execution
        return execution, False, "running"

    def finish(self, token, channel, execution, outcome):
        if self.lose_finish:
            raise PlatformUnavailable("lost")
        self.executions[execution].update(outcome)

    def publish(self, token, event):
        if self.fail_publish:
            raise PlatformUnavailable("down")
        self.published.append(event)
        return "applied"


def spec_from(root: Path) -> Cell:
    return load(root / "cell.yaml")


def _matching(pattern: str, limit: int, name: str = "x") -> str:
    """A random string that fully matches ``pattern`` (the simple regexes cell.yaml uses)."""
    import re
    import secrets
    import string
    from re import _parser as parser  # type: ignore[attr-defined]

    printable = list(string.ascii_letters + string.digits + "-_")

    word = set(string.ascii_letters + string.digits + "_")
    categories = {
        parser.CATEGORY_DIGIT: set(string.digits),
        parser.CATEGORY_NOT_DIGIT: set(printable) - set(string.digits),
        parser.CATEGORY_WORD: word,
        parser.CATEGORY_NOT_WORD: set(printable) - word,
        parser.CATEGORY_SPACE: {" "},
        parser.CATEGORY_NOT_SPACE: set(printable),
    }

    def chars(items: Any) -> list[str]:
        out: set[str] = set()
        negate = False
        for op, arg in items:
            if op is parser.NEGATE:
                negate = True
            elif op is parser.LITERAL:
                out.add(chr(arg))
            elif op is parser.RANGE:
                out |= {chr(c) for c in range(arg[0], arg[1] + 1)}
            elif op is parser.CATEGORY:
                out |= categories.get(arg, set(printable))
        pool = [c for c in printable if c not in out] if negate else sorted(out)
        if not pool:
            raise ValueError(f"no test character for {items!r}")
        return pool

    state = parser.State()

    def shortest(seq: Any) -> int:
        """The fewest characters ``seq`` (a parsed pattern or a list of its items) can match."""
        if not isinstance(seq, parser.SubPattern):
            seq = parser.SubPattern(state, list(seq))
        return int(seq.getwidth()[0])

    def build(items: Any, budget: int) -> str:
        """A match of ``items`` in at most ``budget`` characters when the pattern allows it."""
        items = list(items)
        tails = [shortest(items[k + 1 :]) for k in range(len(items))]
        text = ""
        for k, (op, arg) in enumerate(items):
            room = (
                budget - len(text) - tails[k]
            )  # what this item may use, leaving the rest theirs
            if op is parser.LITERAL:
                text += chr(arg)
            elif op is parser.NOT_LITERAL:
                text += secrets.choice([c for c in printable if ord(c) != arg])
            elif op is parser.ANY:
                text += secrets.choice(printable)
            elif op is parser.IN:
                text += secrets.choice(chars(arg))
            elif op is parser.CATEGORY:
                text += secrets.choice(chars([(op, arg)]))
            elif op in (parser.MAX_REPEAT, parser.MIN_REPEAT):
                low, high, sub = arg
                each = shortest(sub)
                high = min(high, low + 8)
                if each:
                    high = max(low, min(high, room // each))
                count = low + secrets.randbelow(high - low + 1)
                part = ""
                for done in range(count):
                    part += build(sub, room - len(part) - (count - done - 1) * each)
                text += part
            elif op is parser.SUBPATTERN:
                text += build(arg[-1], room)
            elif op is parser.BRANCH:
                fitting = [b for b in arg[1] if shortest(b) <= room] or list(arg[1])
                text += build(secrets.choice(fitting), room)
            # AT (^ $) adds nothing
        return text

    # The old sample (name-<8 hex>) and plain hex keep their entropy when the pattern allows them.
    token = uuid.uuid4().hex
    candidates = (f"{name}-{token[:8]}", f"{name}{token[:8]}", token[:8], token)
    for value in (*candidates, f"{name}-{token}"[:limit], token[:limit]):
        if len(value) <= limit and re.fullmatch(pattern, value):
            return value
    # Otherwise generate, and pick from the matches that fit.
    tree = parser.parse(pattern)
    fits = [
        v
        for v in (build(tree, limit) for _ in range(64))
        if len(v) <= limit and re.fullmatch(pattern, v)
    ]
    if fits:
        # The rarest value carries the most randomness (a fixed branch repeats); then the longest.
        return min(fits, key=lambda v: (fits.count(v), -len(v)))
    raise ValueError(
        f"cannot make a test sample for pattern {pattern!r}; give the field a default"
    )


def sample(f: Field, n: int = 0) -> Any:
    """A valid value for a field (refs are filled in by the caller)."""
    if f.type == "enum":
        return f.values[n % len(f.values)]
    if f.type == "text":
        if f.pattern:
            return _matching(f.pattern, f.max_length or 200, f.name)
        return f"{f.name}-{uuid.uuid4().hex[:8]}"[: f.max_length or 200]
    if f.type in ("int", "bigint", "real"):
        low = f.min if f.min is not None else 1
        high = f.max if f.max is not None else low + 10
        value = min(high, low + n)
        return float(value) if f.type == "real" else int(value)
    if f.type in NUMERIC:
        low_d = Decimal(str(f.min)) if f.min is not None else Decimal(1)
        high_d = Decimal(str(f.max)) if f.max is not None else low_d + 10
        scale = NUMERIC[f.type][1]
        return format(min(high_d, low_d + n + Decimal("0.25")), f".{scale}f")
    if f.type == "currency":
        return ("THB", "USD", "EUR")[n % 3]
    if f.type == "bool":
        return n % 2 == 0
    if f.type == "date":
        return f"2026-10-{10 + n % 10:02d}"
    if f.type == "timestamp":
        return f"2026-10-{10 + n % 10:02d}T08:00:00+00:00"
    if f.type == "json":
        return [n] if f.json_kind == "array" else {"n": n}
    raise ValueError(f.type)


def body(
    r: Resource, refs: dict[str, int], n: int = 0, *, everything: bool = False
) -> dict[str, Any]:
    """A create body: required fields (all fields with ``everything``), refs pointing at ``refs[target]``."""
    out: dict[str, Any] = {}
    for f in r.fields:
        if not (f.required or everything):
            continue
        if f.type == "ref":
            if f.to in refs:
                out[f.name] = refs[f.to]
        else:
            out[f.name] = sample(f, n)
    return out


@dataclass
class Harness:
    cell: Cell
    cluster: LocalCluster
    private_key: str
    public_key: str

    def token(
        self, sub: uuid.UUID, ws: uuid.UUID, *, ttl: int = 600, audience: Any = None
    ) -> dict[str, str]:
        now = int(time.time())
        aud = audience or [self.cell.audience, "platform-api"]
        claims = {
            "iss": ISSUER,
            "aud": aud,
            "sub": str(sub),
            "ws": str(ws),
            "iat": now,
            "exp": now + ttl,
            "jti": uuid.uuid4().hex,
        }
        return {
            "Authorization": f"Bearer {jwt.encode(claims, self.private_key, algorithm='RS256')}"
        }

    def client(self, platform: FakePlatform) -> TestClient:
        return TestClient(
            create_app(
                self.cell,
                lambda: self.cluster.connect(self.cell.role("api")),
                TokenVerifier(self.public_key, ISSUER, self.cell.audience),
                platform,
            )
        )

    def superuser(self, query: str, params: tuple = ()) -> list[tuple]:
        with self.cluster.connect("postgres", self.cell.schema) as conn:
            return conn.execute(query, params).fetchall()


@pytest.fixture(scope="session")
def harness(request) -> Iterator[Harness]:
    """Uses the ``cell_root`` fixture of the cell's conftest (the repository root)."""
    root: Path = request.getfixturevalue("cell_root")
    cell = spec_from(root)
    tmp = Path(tempfile.mkdtemp(prefix="ck-"))
    cluster = LocalCluster(Names(cell), tmp / "data", tmp / "sock")
    cluster.init()
    cluster.start()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public = (
        key.public_key()
        .public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        .decode()
    )
    from cellkit import refs

    # SPEC-006: writes accept any cross-service id unless a test turns this off (and feeds a reader).
    refs.AUTOTRUST = True
    # Never reach a real broker or database from tests, whatever the developer's shell exports.
    for name in [n for n in os.environ if n.startswith(f"{cell.env}_KAFKA_")] + [
        f"{cell.env}_REFS_DATABASE_URL",
        f"{cell.env}_RELAY_DATABASE_URL",
    ]:
        os.environ.pop(name, None)
    try:
        cluster.bootstrap()
        migrate(cluster)
        yield Harness(cell, cluster, private, public)
    finally:
        cluster.stop()
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture
def platform() -> FakePlatform:
    return FakePlatform()


@pytest.fixture
def owner(harness, platform) -> dict[str, str]:
    actor, ws = uuid.uuid4(), uuid.uuid4()
    cell = harness.cell
    # The owner may also import (legacy_id), which needs :admin on the resource.
    admin = {f"{cell.name}.{r.name}:admin" for r in cell.resources}
    platform.grants[actor] = set(cell.permissions()) | admin
    return harness.token(actor, ws)


@pytest.fixture
def client(harness, platform) -> TestClient:
    return harness.client(platform)
