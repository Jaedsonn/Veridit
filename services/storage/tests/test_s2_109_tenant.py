"""Provas por tenant (#109, RF26): o dono é o tenant, o autor é quem pediu a captura"""

import json
import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from storage_service.adapters.memory_store import InMemoryObjectStore
from storage_service.models import EvidenceFileRecord
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database

from .conftest import gateway_headers
from .test_queries import INTERNAL, PNG, _sha

ORG = 10**15 + 3


def _personal(user_id: int) -> dict[str, str]:
    return gateway_headers(user_id, f"u{user_id}@x.com")


def _in_org(user_id: int, tenant_id: int = ORG, role: str = "member") -> dict[str, str]:
    return {**_personal(user_id), "X-Tenant-Id": str(tenant_id), "X-Tenant-Role": role}


async def _store(client: AsyncClient, metadata: dict[str, Any]) -> dict[str, Any]:
    body = {
        "capture_id": str(uuid.uuid4()),
        "url": "https://exemplo.com.br/noticia",
        "started_at": "2026-12-07T11:59:50Z",
        "finished_at": "2026-12-07T11:59:58Z",
        "user_agent": "UA",
        "egress_ip": "203.0.113.20",
        **metadata,
    }
    res = await client.post(
        "/internal/evidences",
        data={"metadata": json.dumps(body)},
        files={"screenshot": ("f", PNG, "image/png")},
        headers=INTERNAL,
    )
    assert res.status_code == 201, res.text
    stored: dict[str, Any] = res.json()
    return stored


async def _org_evidence(client: AsyncClient, author: int = 7) -> dict[str, Any]:
    return await _store(client, {"tenant_id": ORG, "created_by_user_id": author})


async def test_members_list_and_open_every_evidence_of_the_organization(
    client: AsyncClient, clock: Any
) -> None:
    by_ana = await _org_evidence(client, author=7)
    clock.advance(minutes=1)
    by_bruno = await _org_evidence(client, author=9)
    personal = await _store(client, {"tenant_id": 7, "created_by_user_id": 7})

    listed = (await client.get("/evidences", headers=_in_org(9))).json()["items"]
    assert [(e["evidence_id"], e["created_by_user_id"]) for e in listed] == [
        (by_bruno["evidence_id"], 9),
        (by_ana["evidence_id"], 7),
    ]

    # Bruno abre a prova da Ana: sabe quem pediu, mas o storage não tem o e-mail dela
    detail = (await client.get(f"/evidences/{by_ana['evidence_id']}", headers=_in_org(9))).json()
    assert (detail["created_by_user_id"], detail["owner_email"]) == (7, None)
    own = (await client.get(f"/evidences/{by_bruno['evidence_id']}", headers=_in_org(9))).json()
    assert (own["created_by_user_id"], own["owner_email"]) == (9, "u9@x.com")

    # A conta pessoal da Ana só vê a prova pessoal
    mine = (await client.get("/evidences", headers=_personal(7))).json()["items"]
    assert [e["evidence_id"] for e in mine] == [personal["evidence_id"]]


@pytest.mark.parametrize(
    "path",
    ["", "/download?file=screenshot", "/package", "/audit", "/report"],
    ids=lambda p: p or "detalhe",
)
@pytest.mark.parametrize(
    "headers",
    [_personal(7), _personal(8), _in_org(7, ORG + 1, "admin")],
    ids=["autora-na-conta-pessoal", "estranho", "outra-organizacao"],
)
async def test_evidence_of_another_tenant_is_404_on_every_route(
    client: AsyncClient, path: str, headers: dict[str, str]
) -> None:
    """IDOR: nem a própria autora vê a prova da organização fora do contexto dela"""
    stored = await _org_evidence(client, author=7)

    res = await client.get(f"/evidences/{stored['evidence_id']}{path}", headers=headers)
    missing = await client.get(f"/evidences/{uuid.uuid4()}{path}", headers=headers)

    assert res.status_code == missing.status_code == 404
    assert res.json() == missing.json()


async def test_objects_go_under_the_tenant_prefix_and_the_manifest_has_owner_and_author(
    client: AsyncClient, store: InMemoryObjectStore
) -> None:
    stored = await _org_evidence(client, author=9)

    keys = sorted(store.objects)
    assert keys == [
        f"tenants/{ORG}/{stored['capture_id']}/manifest.json",
        f"tenants/{ORG}/{stored['capture_id']}/screenshot.png",
    ]
    manifest = json.loads(store.latest(keys[0]))
    assert (manifest["tenant_id"], manifest["created_by_user_id"]) == (ORG, 9)


async def test_key_outside_the_tenant_prefix_is_refused_without_reading(
    client: AsyncClient, db: Database, audit: InMemoryAuditLogger
) -> None:
    """Só um registro adulterado aponta para outro tenant: nada é lido nem entregue"""
    stored = await _org_evidence(client)
    async with db.session_factory() as session:
        await session.execute(
            update(EvidenceFileRecord)
            .where(EvidenceFileRecord.kind == "screenshot")
            .values(object_key=f"tenants/{ORG + 1}/alheia/screenshot.png")
        )
        await session.commit()

    res = await client.get(
        f"/evidences/{stored['evidence_id']}/download?file=screenshot", headers=_in_org(7)
    )

    assert (res.status_code, res.json()["detail"]["code"]) == (409, "integrity_violation")
    [violation] = [e for e in audit.events if e.action == "storage.evidence.integrity_violation"]
    assert violation.metadata["reason"] == "key_outside_tenant"
    assert violation.tenant_id == ORG


async def test_legacy_personal_key_still_downloads(
    client: AsyncClient, db: Database, store: InMemoryObjectStore
) -> None:
    """Provas de antes da #109 ficam em `{user_id}/…` (o Object Lock não deixa mover); na conta
    pessoal esse prefixo é do próprio tenant"""
    stored = await _store(client, {"tenant_id": 7, "created_by_user_id": 7})
    new_key = next(k for k in store.objects if k.endswith("screenshot.png"))
    legacy_key = new_key.removeprefix("tenants/")
    store.objects[legacy_key] = store.objects[new_key]
    async with db.session_factory() as session:
        await session.execute(
            update(EvidenceFileRecord)
            .where(EvidenceFileRecord.object_key == new_key)
            .values(object_key=legacy_key)
        )
        await session.commit()

    res = await client.get(
        f"/evidences/{stored['evidence_id']}/download?file=screenshot", headers=_personal(7)
    )

    assert res.status_code == 200
    assert res.headers["X-Content-SHA256"] == _sha(PNG)


async def test_metadata_from_a_capture_worker_before_109_is_the_personal_account(
    client: AsyncClient,
) -> None:
    """Durante o deploy o worker antigo ainda manda `user_id`: a prova é da conta pessoal"""
    stored = await _store(client, {"user_id": 7})

    detail = (await client.get(f"/evidences/{stored['evidence_id']}", headers=_personal(7))).json()
    assert detail["created_by_user_id"] == 7


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"tenant_id": ORG},
        {"user_id": 7, "tenant_id": ORG, "created_by_user_id": 7},
    ],
    ids=["sem-dono", "sem-autor", "formatos-misturados"],
)
async def test_metadata_needs_owner_and_author(
    client: AsyncClient, metadata: dict[str, Any]
) -> None:
    body = {
        "capture_id": str(uuid.uuid4()),
        "url": "https://exemplo.com.br/",
        "started_at": "2026-12-07T11:59:50Z",
        "finished_at": "2026-12-07T11:59:58Z",
        "user_agent": "UA",
        "egress_ip": "203.0.113.20",
        **metadata,
    }
    res = await client.post(
        "/internal/evidences",
        data={"metadata": json.dumps(body)},
        files={"screenshot": ("f", PNG, "image/png")},
        headers=INTERNAL,
    )
    assert res.status_code == 422, res.text


async def test_public_verification_does_not_reveal_owner_or_author(client: AsyncClient) -> None:
    stored = await _org_evidence(client, author=9)

    for sha256 in (_sha(PNG), stored["manifest_sha256"]):
        res = await client.post("/verify", json={"sha256": sha256}, headers=INTERNAL)
        body = res.json()
        assert set(body) == {"found", "registered_at", "kind"}
        assert str(ORG) not in res.text and "created_by" not in res.text


async def test_store_audit_carries_the_tenant_explicitly(
    client: AsyncClient, audit: InMemoryAuditLogger
) -> None:
    """A chamada interna não tem usuário de onde herdar o tenant (#110)"""
    await _org_evidence(client, author=9)

    [stored] = [e for e in audit.events if e.action == "storage.evidence.stored"]
    assert (stored.tenant_id, stored.actor_id) == (ORG, 9)
