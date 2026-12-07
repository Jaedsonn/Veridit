"""Âncora diária da trilha (#34): log, e-mail para os admins e alerta de cadeia quebrada"""

from dataclasses import replace
from datetime import UTC, datetime

from structlog.testing import capture_logs

from monitoring_service.adapters.memory_repo import InMemoryAuditEventRepository
from monitoring_service.anchor import publish_anchor
from veriditi_common.audit import AuditEvent, AuditOutcome
from veriditi_common.notifications import InMemoryNotifier

NOW = datetime(2026, 12, 7, 6, 0, tzinfo=UTC)
ADMINS = ["seguranca@veriditi.app", "auditoria@veriditi.app"]


async def _repo(count: int) -> InMemoryAuditEventRepository:
    repo = InMemoryAuditEventRepository()
    for _ in range(count):
        event = AuditEvent(
            service="auth", action="auth.user.registered", outcome=AuditOutcome.SUCCESS
        )
        await repo.add(event, received_at=NOW)
    return repo


async def test_healthy_chain_publishes_the_anchor_to_each_admin() -> None:
    repo = await _repo(3)
    notifier = InMemoryNotifier()

    with capture_logs() as logs:
        result = await publish_anchor(repo, notifier, ADMINS, clock=lambda: NOW)

    assert result.valid is True
    [line] = [entry for entry in logs if entry["event"] == "audit_chain_anchor"]
    assert line["last_hash"] == repo.rows[-1].hash
    assert [n.to for n in notifier.sent] == ADMINS
    assert {n.template for n in notifier.sent} == {"audit_anchor"}
    assert notifier.sent[0].idempotency_key == "audit_anchor:20261207:3:ok:0"
    assert notifier.sent[0].data["last_hash"] == repo.rows[-1].hash
    assert notifier.sent[0].data["checked_at"] == "2026-12-07T06:00:00+00:00"


async def test_broken_chain_is_an_error_and_an_alert() -> None:
    repo = await _repo(3)
    repo.rows[0] = replace(repo.rows[0], action="auth.user.deleted")
    notifier = InMemoryNotifier()

    with capture_logs() as logs:
        result = await publish_anchor(repo, notifier, ADMINS[:1], clock=lambda: NOW)

    assert (result.valid, result.broken_id, result.reason) == (False, 1, "hash")
    assert [e["log_level"] for e in logs if e["event"] == "audit_chain_broken"] == ["error"]
    assert notifier.sent[0].data["valid"] is False
    assert notifier.sent[0].idempotency_key == "audit_anchor:20261207:0:broken:0"


async def test_without_admins_only_logs() -> None:
    notifier = InMemoryNotifier()
    with capture_logs() as logs:
        await publish_anchor(await _repo(1), notifier, [], clock=lambda: NOW)

    assert notifier.sent == []
    assert "audit_anchor_without_admins" in [e["event"] for e in logs]
