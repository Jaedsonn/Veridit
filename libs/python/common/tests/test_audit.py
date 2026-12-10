import asyncio
import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import httpx
import pytest
import respx
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr, ValidationError
from structlog.contextvars import bound_contextvars
from structlog.testing import capture_logs

from veriditi_common.audit import (
    AuditEvent,
    AuditLoggerDep,
    AuditOutcome,
    HttpAuditLogger,
    InMemoryAuditLogger,
    get_audit_logger,
)
from veriditi_common.errors import AppError, install_error_handlers
from veriditi_common.middleware import (
    REQUEST_ID_HEADER,
    RequestContextMiddleware,
    set_current_tenant_id,
)
from veriditi_common.security import (
    INTERNAL_TOKEN_HEADER,
    CurrentUserDep,
    install_internal_auth,
)

JsonLogs = Callable[[], list[dict[str, Any]]]
TOKEN = "test-internal-token-0123456789"
BASE_URL = "http://monitoring.test"
EVENTS_URL = f"{BASE_URL}/internal/events"
RID = "3f2b8c1e-8a4e-4a39-9a2b-1f1e0c9d7a55"


def _event(**overrides: Any) -> AuditEvent:
    values: dict[str, Any] = {
        "service": "auth",
        "action": "auth.user.registered",
        "outcome": "success",
    }
    values.update(overrides)
    return AuditEvent(**values)


def test_defaults_are_uuid4_and_utc_now() -> None:
    event = _event()

    assert event.event_id.version == 4
    assert event.occurred_at.utcoffset() == timedelta(0)
    assert abs(datetime.now(UTC) - event.occurred_at) < timedelta(seconds=1)
    assert event.metadata == {}


def test_occurred_at_must_be_aware_and_becomes_utc() -> None:
    with pytest.raises(ValidationError):
        _event(occurred_at=datetime(2026, 1, 1, 9, 0))

    bahia = datetime(2026, 1, 1, 9, 0, tzinfo=timezone(timedelta(hours=-3)))
    assert _event(occurred_at=bahia).occurred_at == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert _event(occurred_at=bahia).occurred_at.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    "raw", ["0001-01-01T00:00:00+01:00", "9999-12-31T23:59:59-01:00"], ids=["below", "above"]
)
def test_occurred_at_overflowing_utc_is_a_validation_error(raw: str) -> None:
    with pytest.raises(ValidationError) as exc:
        _event(occurred_at=raw)

    assert exc.value.errors()[0]["loc"] == ("occurred_at",)


@pytest.mark.parametrize("action", ["auth.user.registered", "auth.session.login_failed"])
def test_valid_actions(action: str) -> None:
    assert _event(action=action).action == action


@pytest.mark.parametrize(
    ("service", "action"),
    [
        ("auth", "auth.user"),
        ("auth", "Auth.user.registered"),
        ("auth", "auth..x"),
        ("auth", "auth.user." + "x" * 71),
        ("auth", "notification.email.sent"),
    ],
)
def test_invalid_actions(service: str, action: str) -> None:
    with pytest.raises(ValidationError):
        _event(service=service, action=action)


@pytest.mark.parametrize(
    "overrides",
    [
        {"service": "a" * 41, "action": "a" * 41 + ".x.y"},
        {"service": "api-gw", "action": "api_gw.x.y"},
        {"service": "Auth", "action": "auth.x.y"},
        {"resource_type": "r" * 41},
        {"resource_id": "r" * 65},
        {"actor_id": 0},
        {"actor_id": 2**63},
        {"outcome": "ok"},
        {"extra": 1},
        {"metadata": {"x": object()}},
        {"actor_ip": "999.1.1.1"},
        {"actor_ip": "fe80::1%" + "a" * 80},
    ],
)
def test_constraints_from_ddl(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _event(**overrides)


@pytest.mark.parametrize("ip", ["203.0.113.5", "2001:db8::1"])
def test_actor_ip_accepts_ipv4_and_ipv6(ip: str) -> None:
    assert _event(actor_ip=ip).model_dump(mode="json")["actor_ip"] == ip


def test_json_dump_and_round_trip() -> None:
    event = _event(
        actor_id=42,
        actor_ip="203.0.113.5",
        request_id=RID,
        resource_type="user",
        resource_id="42",
        outcome=AuditOutcome.FAILURE,
        metadata={"reason": "x", "n": [1, 2]},
    )

    dump = event.model_dump(mode="json")

    assert set(dump) == {
        "event_id",
        "occurred_at",
        "service",
        "action",
        "outcome",
        "tenant_id",
        "actor_id",
        "actor_ip",
        "request_id",
        "resource_type",
        "resource_id",
        "metadata",
    }
    assert dump["actor_ip"] == "203.0.113.5"
    assert dump["outcome"] == "failure"
    assert dump["request_id"] == RID
    assert datetime.fromisoformat(dump["occurred_at"]) == event.occurred_at
    assert AuditEvent.model_validate(dump) == event


async def test_in_memory_logger_records() -> None:
    audit = InMemoryAuditLogger()

    await audit.record(_event())
    await audit.record(_event(action="auth.session.login_failed", outcome="failure"))

    assert audit.actions() == ["auth.user.registered", "auth.session.login_failed"]


@pytest.mark.parametrize("base_url", [BASE_URL, BASE_URL + "/"])
async def test_http_logger_posts_event(base_url: str) -> None:
    event = _event(request_id=RID)
    async with httpx.AsyncClient() as client, respx.mock() as mock:
        route = mock.post(EVENTS_URL).respond(202)
        await HttpAuditLogger(client, base_url, SecretStr(TOKEN)).record(event)

    request = route.calls.last.request
    assert json.loads(request.content) == event.model_dump(mode="json")
    assert request.headers["X-Internal-Token"] == TOKEN
    assert request.headers[REQUEST_ID_HEADER] == RID
    assert request.extensions["timeout"]["read"] == 2.0


async def test_http_logger_uses_request_id_from_context() -> None:
    async with httpx.AsyncClient() as client, respx.mock() as mock:
        route = mock.post(EVENTS_URL).respond(202)
        with bound_contextvars(request_id=RID):
            await HttpAuditLogger(client, BASE_URL, SecretStr(TOKEN)).record(_event())

    assert route.calls.last.request.headers[REQUEST_ID_HEADER] == RID


FAILURES: list[tuple[str, Any]] = [
    ("ConnectError", httpx.ConnectError("recusado")),
    ("ReadTimeout", httpx.ReadTimeout("lento")),
    ("HTTPStatusError", httpx.Response(500)),
    ("HTTPStatusError", httpx.Response(422)),
]


@pytest.mark.parametrize(("error_type", "outcome"), FAILURES)
async def test_http_logger_never_raises_and_logs_fallback(error_type: str, outcome: Any) -> None:
    event = _event()
    async with httpx.AsyncClient() as client, respx.mock() as mock:
        route = mock.post(EVENTS_URL)
        if isinstance(outcome, httpx.Response):
            route.mock(return_value=outcome)
        else:
            route.mock(side_effect=outcome)
        with capture_logs() as logs:
            await HttpAuditLogger(client, BASE_URL, SecretStr(TOKEN)).record(event)

    [entry] = logs
    assert entry["event"] == "audit_delivery_failed"
    assert entry["log_level"] == "error"
    assert entry["audit_fallback"] is True
    assert entry["error_type"] == error_type
    assert entry["audit_event"]["event_id"] == str(event.event_id)
    if isinstance(outcome, httpx.Response):
        assert entry["status_code"] == outcome.status_code
    assert TOKEN not in json.dumps(logs, default=str)


async def test_http_logger_with_closed_client_does_not_raise() -> None:
    client = httpx.AsyncClient()
    await client.aclose()

    with capture_logs() as logs:
        await HttpAuditLogger(client, BASE_URL, SecretStr(TOKEN)).record(_event())

    assert logs[0]["error_type"] == "RuntimeError"


async def test_fallback_json_output_has_no_token(json_logs: JsonLogs) -> None:
    async with httpx.AsyncClient() as client, respx.mock() as mock:
        mock.post(EVENTS_URL).mock(side_effect=httpx.ConnectError("recusado"))
        await HttpAuditLogger(client, BASE_URL, SecretStr(TOKEN)).record(_event())

    [line] = [e for e in json_logs() if e["event"] == "audit_delivery_failed"]
    assert line["audit_fallback"] is True
    assert TOKEN not in json.dumps(json_logs())


async def test_request_succeeds_when_monitoring_is_down(json_logs: JsonLogs) -> None:
    app = FastAPI()
    install_error_handlers(app)

    @app.post("/x", status_code=201)
    async def create(audit: AuditLoggerDep) -> dict[str, str]:
        await audit.record(_event())
        return {"ok": "1"}

    app.add_middleware(RequestContextMiddleware)

    async with httpx.AsyncClient() as http, respx.mock() as mock:
        mock.post(EVENTS_URL).mock(side_effect=httpx.ConnectError("recusado"))
        app.state.audit_logger = HttpAuditLogger(http, BASE_URL, SecretStr(TOKEN))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            resp = await client.post("/x")

    assert resp.status_code == 201
    [line] = [e for e in json_logs() if e["event"] == "audit_delivery_failed"]
    assert line["audit_fallback"] is True
    assert line["level"] == "error"
    assert line["request_id"] == resp.headers[REQUEST_ID_HEADER]


def test_get_audit_logger_requires_app_state() -> None:
    request = Request({"type": "http", "app": FastAPI()})

    with pytest.raises(RuntimeError, match="audit_logger"):
        get_audit_logger(request)


def test_event_id_is_uuid() -> None:
    assert isinstance(_event().event_id, uuid.UUID)


def _audited_app(audit: InMemoryAuditLogger) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.state.audit_logger = audit

    @app.post("/ok")
    async def ok(audit: AuditLoggerDep) -> dict[str, str]:
        await audit.record(_event())
        return {"ok": "1"}

    @app.post("/login")
    async def login(audit: AuditLoggerDep) -> None:
        await audit.record(_event(action="auth.session.login_failed", outcome="failure"))
        raise AppError(401, "invalid_credentials", "E-mail ou senha incorretos.")

    @app.post("/boom")
    async def boom(audit: AuditLoggerDep) -> None:
        await audit.record(_event(action="auth.session.login_failed", outcome="failure"))
        raise RuntimeError("explodiu")

    app.add_middleware(RequestContextMiddleware)
    return app


@pytest.mark.parametrize(("path", "status"), [("/ok", 200), ("/login", 401), ("/boom", 500)])
async def test_event_is_delivered_exactly_once_even_on_error(path: str, status: int) -> None:
    audit = InMemoryAuditLogger()
    app = _audited_app(audit)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        resp = await client.post(path)

    assert resp.status_code == status
    assert len(audit.events) == 1


def test_validation_error_does_not_repeat_metadata() -> None:
    with pytest.raises(ValidationError) as caught:
        _event(action="notification.x.y", metadata={"password": "hunter2"})

    assert "hunter2" not in str(caught.value)


async def test_unserializable_metadata_does_not_raise() -> None:
    event = _event()
    event.metadata["x"] = object()

    async with httpx.AsyncClient() as client, respx.mock(assert_all_called=False) as mock:
        route = mock.post(EVENTS_URL).respond(202)
        with capture_logs() as logs:
            await HttpAuditLogger(client, BASE_URL, SecretStr(TOKEN)).record(event)

    assert not route.called
    [entry] = logs
    assert entry["error_type"] == "PydanticSerializationError"
    assert entry["audit_event"]["event_id"] == str(event.event_id)
    assert entry["audit_event"]["metadata"]["x"].startswith("<object")


def test_request_id_defaults_to_current_request() -> None:
    assert _event().request_id is None
    with bound_contextvars(request_id=RID):
        assert _event().request_id == uuid.UUID(RID)
        assert _event(request_id=None).request_id is None
    with bound_contextvars(request_id="nao-e-uuid"):
        assert _event().request_id is None


async def test_record_after_drain_is_delivered_directly() -> None:
    audit = InMemoryAuditLogger()
    app = FastAPI()
    app.state.audit_logger = audit
    spawned: list[asyncio.Task[None]] = []

    @app.post("/n", status_code=202)
    async def n(logger: AuditLoggerDep) -> dict[str, str]:
        async def later() -> None:
            await asyncio.sleep(0.01)
            await logger.record(_event(action="auth.user.late", outcome="failure"))

        spawned.append(asyncio.get_running_loop().create_task(later()))
        return {}

    app.add_middleware(RequestContextMiddleware)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        assert (await client.post("/n")).status_code == 202
    await asyncio.gather(*spawned)

    assert audit.actions() == ["auth.user.late"]


async def test_circular_metadata_falls_back_to_minimal_event() -> None:
    event = _event()
    event.metadata["self"] = event.metadata

    async with httpx.AsyncClient() as client, respx.mock(assert_all_called=False) as mock:
        mock.post(EVENTS_URL).respond(202)
        with capture_logs() as logs:
            await HttpAuditLogger(client, BASE_URL, SecretStr(TOKEN)).record(event)

    [entry] = logs
    assert entry["audit_fallback"] is True
    assert entry["audit_event"] == {
        "event_id": str(event.event_id),
        "service": "auth",
        "action": "auth.user.registered",
        "outcome": "success",
        "occurred_at": event.occurred_at.isoformat(),
    }


def _nested(depth: int) -> dict[str, Any]:
    value: dict[str, Any] = {"leaf": 1}
    for _ in range(depth - 1):
        value = {"k": value}
    return value


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"metadata": {"x": float("nan")}}, id="nan"),
        pytest.param({"metadata": {"x": [float("inf")]}}, id="infinity"),
        pytest.param({"metadata": {"x": 2**63}}, id="int-above-bigint"),
        pytest.param({"metadata": {"x": -(2**63) - 1}}, id="int-below-bigint"),
        pytest.param({"metadata": {"x": "\ud800"}}, id="surrogate-value"),
        pytest.param({"metadata": {"\udc00": "x"}}, id="surrogate-key"),
        pytest.param({"resource_id": "\ud800"}, id="surrogate-resource_id"),
        pytest.param({"resource_type": "\udc00"}, id="surrogate-resource_type"),
        pytest.param({"metadata": _nested(9)}, id="depth-9"),
        pytest.param({"metadata": {"blob": "a" * (16 * 1024 - 10)}}, id="16-kib-plus-1"),
        pytest.param({"occurred_at": "0999-12-31T23:59:59Z"}, id="year-999"),
        pytest.param({"occurred_at": "1000-01-01T00:30:00+01:00"}, id="year-999-in-utc"),
    ],
)
def test_producer_cannot_build_what_the_monitoring_refuses(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _event(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"metadata": {"x": 2**63 - 1, "y": -(2**63), "f": 1e308}}, id="bounds"),
        pytest.param({"metadata": _nested(8)}, id="depth-8"),
        pytest.param({"metadata": {"blob": "a" * (16 * 1024 - 11)}}, id="16-kib"),
        pytest.param({"occurred_at": "1000-01-01T00:00:00Z"}, id="first-datetime"),
        pytest.param({"occurred_at": "9999-12-31T23:59:59.999999Z"}, id="last-datetime"),
    ],
)
def test_values_at_the_limits_are_valid(overrides: dict[str, Any]) -> None:
    _event(**overrides)


async def test_in_memory_logger_revalidates_mutated_metadata() -> None:
    event = _event()
    event.metadata["x"] = float("nan")

    with pytest.raises(ValidationError):
        await InMemoryAuditLogger().record(event)


def test_tenant_id_is_none_outside_a_request() -> None:
    assert _event().tenant_id is None


def test_tenant_id_defaults_to_the_active_tenant_and_explicit_wins() -> None:
    set_current_tenant_id(7)
    try:
        assert _event().tenant_id == 7
        assert _event(tenant_id=2**40).tenant_id == 2**40
        # None explícito é "sem tenant", não "herda"
        assert _event(tenant_id=None).tenant_id is None
    finally:
        set_current_tenant_id(None)


@pytest.mark.parametrize("value", [0, -1, 2**63, "abc"])
def test_tenant_id_must_be_a_positive_bigint(value: Any) -> None:
    with pytest.raises(ValidationError):
        _event(tenant_id=value)


async def test_tenant_id_travels_in_the_http_payload() -> None:
    with respx.mock(assert_all_called=False) as router:
        route = router.post(EVENTS_URL).respond(202)
        async with httpx.AsyncClient() as client:
            await HttpAuditLogger(client, BASE_URL, SecretStr(TOKEN)).record(
                _event(tenant_id=10**15 + 3)
            )

    assert json.loads(route.calls.last.request.content)["tenant_id"] == 10**15 + 3


async def test_in_memory_logger_keeps_the_tenant_id() -> None:
    logger = InMemoryAuditLogger()
    await logger.record(_event(tenant_id=9))

    assert logger.events[0].tenant_id == 9


def _tenant_app() -> FastAPI:
    app = FastAPI()
    install_internal_auth(app, SecretStr(TOKEN))
    install_error_handlers(app)

    @app.get("/act")
    async def act(user: CurrentUserDep, audit: AuditLoggerDep) -> dict[str, str]:
        await audit.record(_event(actor_id=user.id))
        return {"ok": "1"}

    @app.get("/anonymous")
    async def anonymous(audit: AuditLoggerDep) -> dict[str, str]:
        await audit.record(_event())
        return {"ok": "1"}

    app.state.audit_logger = InMemoryAuditLogger()
    app.add_middleware(RequestContextMiddleware)
    return app


def _gateway(tenant: int, user: int = 5) -> dict[str, str]:
    return {
        INTERNAL_TOKEN_HEADER: TOKEN,
        "X-User-Id": str(user),
        "X-User-Email": "a@x.com",
        "X-Tenant-Id": str(tenant),
        "X-Tenant-Role": "admin",
    }


async def test_event_inherits_the_request_tenant_without_leaking_to_the_next_one() -> None:
    app = _tenant_app()
    logger: InMemoryAuditLogger = app.state.audit_logger
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        await client.get("/act", headers=_gateway(5))
        # Mesma task do teste: sem tenant, a requisição seguinte não herda o da anterior
        await client.get("/anonymous")
        await client.get("/act", headers=_gateway(5, user=5))
        await client.get("/anonymous")

    assert [e.tenant_id for e in logger.events] == [5, None, 5, None]
    # E fora de qualquer requisição o contexto também ficou limpo
    assert _event().tenant_id is None
