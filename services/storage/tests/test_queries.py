"""Consulta, download verificado e verificação pública (#28, RF16/RF17)"""

import hashlib
import io
import json
import uuid
import zipfile
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import AsyncClient

from storage_service.adapters.memory_store import InMemoryObjectStore
from storage_service.adapters.memory_timeline import InMemoryTimeline
from storage_service.ports import TimelineEntry
from veriditi_common.audit import AuditOutcome, InMemoryAuditLogger
from veriditi_common.security import INTERNAL_TOKEN_HEADER

from .conftest import gateway_headers

TOKEN = "test-internal-token-0123456789"
INTERNAL = {INTERNAL_TOKEN_HEADER: TOKEN}
PNG = b"\x89PNG\r\n\x1a\n" + b"tela" * 500
HTML = b"<!doctype html><p>conteudo</p>"
VIDEO = b"\x1aE\xdf\xa3" + b"quadro" * 300


def _user(user_id: int) -> dict[str, str]:
    return gateway_headers(user_id, f"u{user_id}@x.com")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def _store(
    client: AsyncClient, user_id: int, files: dict[str, tuple[bytes, str]], **meta: Any
) -> dict[str, Any]:
    metadata = {
        "capture_id": str(uuid.uuid4()),
        "tenant_id": user_id,
        "created_by_user_id": user_id,
        "url": "https://exemplo.com.br/noticia",
        "started_at": "2026-12-07T11:59:50Z",
        "finished_at": "2026-12-07T11:59:58Z",
        "user_agent": "UA",
        "egress_ip": "203.0.113.20",
        "title": "Publicação ofensiva",
        **meta,
    }
    res = await client.post(
        "/internal/evidences",
        data={"metadata": json.dumps(metadata)},
        files={k: ("f", data, ctype) for k, (data, ctype) in files.items()},
        headers=INTERNAL,
    )
    assert res.status_code == 201, res.text
    body: dict[str, Any] = res.json()
    return body


async def test_list_shows_only_my_evidences_newest_first_with_cursor(
    client: AsyncClient, clock: Any
) -> None:
    first = await _store(client, 7, {"screenshot": (PNG, "image/png")})
    clock.advance(minutes=1)
    second = await _store(client, 7, {"video": (VIDEO, "video/webm")}, title=None)
    await _store(client, 8, {"html": (HTML, "text/html")})

    page = (await client.get("/evidences?limit=1", headers=_user(7))).json()
    rest = (
        await client.get(f"/evidences?limit=1&cursor={page['next_cursor']}", headers=_user(7))
    ).json()

    assert [i["evidence_id"] for i in page["items"]] == [second["evidence_id"]]
    assert [i["evidence_id"] for i in rest["items"]] == [first["evidence_id"]]
    assert rest["next_cursor"] is None
    item = rest["items"][0]
    assert item["title"] == "Publicação ofensiva"
    assert item["url"] == "https://exemplo.com.br/noticia"
    assert item["kinds"] == ["screenshot"]
    assert page["items"][0]["title"] is None

    only_video = (await client.get("/evidences?kind=video", headers=_user(7))).json()
    assert [i["evidence_id"] for i in only_video["items"]] == [second["evidence_id"]]
    assert (await client.get("/evidences?cursor=lixo", headers=_user(7))).status_code == 422
    assert (await client.get("/evidences", headers=INTERNAL)).status_code == 401


async def test_detail_has_counts_owner_hashes_and_retention(
    client: AsyncClient, audit: InMemoryAuditLogger
) -> None:
    stored = await _store(
        client, 7, {"screenshot": (PNG, "image/png"), "video": (VIDEO, "video/mp4")}
    )

    res = await client.get(f"/evidences/{stored['evidence_id']}", headers=_user(7))

    assert res.status_code == 200
    body = res.json()
    assert (body["images"], body["videos"]) == (1, 1)
    assert body["owner_email"] == "u7@x.com"
    assert body["manifest_sha256"] == stored["manifest_sha256"]
    assert body["retention_until"] == stored["retention_until"]
    assert {f["kind"]: f["sha256"] for f in body["files"]}["screenshot"] == _sha(PNG)
    viewed = [e for e in audit.events if e.action == "storage.evidence.viewed"]
    assert [e.resource_id for e in viewed] == [stored["evidence_id"]]


@pytest.mark.parametrize(
    "path",
    ["", "/download?file=screenshot", "/package", "/audit", "/report"],
    ids=lambda p: p or "detalhe",
)
async def test_other_people_cannot_reach_my_evidence(client: AsyncClient, path: str) -> None:
    stored = await _store(client, 7, {"screenshot": (PNG, "image/png")})

    res = await client.get(f"/evidences/{stored['evidence_id']}{path}", headers=_user(8))
    missing = await client.get(f"/evidences/{uuid.uuid4()}{path}", headers=_user(8))

    # Igual à prova inexistente: não revela que o id existe
    assert res.status_code == missing.status_code == 404
    assert res.json() == missing.json()
    assert res.json()["detail"]["code"] == "evidence_not_found"


async def test_download_streams_the_verified_file(
    client: AsyncClient, audit: InMemoryAuditLogger
) -> None:
    stored = await _store(client, 7, {"screenshot": (PNG, "image/png")})
    eid = stored["evidence_id"]

    res = await client.get(f"/evidences/{eid}/download?file=screenshot", headers=_user(7))

    assert res.status_code == 200
    assert res.content == PNG
    assert res.headers["x-content-sha256"] == _sha(PNG)
    assert res.headers["content-type"] == "image/png"
    assert res.headers["content-disposition"] == (
        f'attachment; filename="veriditi-{eid}-screenshot.png"'
    )
    downloaded = [e for e in audit.events if e.action == "storage.evidence.downloaded"]
    assert downloaded[0].metadata == {"file": "screenshot", "sha256": _sha(PNG)}

    manifest = await client.get(f"/evidences/{eid}/download?file=manifest", headers=_user(7))
    assert _sha(manifest.content) == stored["manifest_sha256"]
    absent = await client.get(f"/evidences/{eid}/download?file=video", headers=_user(7))
    assert absent.status_code == 404
    assert absent.json()["detail"]["code"] == "file_not_found"


async def test_tampered_object_is_409_and_nothing_is_delivered(
    client: AsyncClient, store: InMemoryObjectStore, audit: InMemoryAuditLogger
) -> None:
    stored = await _store(client, 7, {"screenshot": (PNG, "image/png")})
    eid = stored["evidence_id"]
    key = next(k for k in store.objects if k.endswith("screenshot.png"))
    store.tamper(key, PNG + b"alterado")

    for path in ("/download?file=screenshot", "/package"):
        res = await client.get(f"/evidences/{eid}{path}", headers=_user(7))
        assert res.status_code == 409, path
        assert res.json()["detail"]["code"] == "integrity_violation"
        assert PNG not in res.content

    violations = [e for e in audit.events if e.action == "storage.evidence.integrity_violation"]
    assert len(violations) == 2
    assert violations[0].outcome is AuditOutcome.FAILURE
    assert violations[0].metadata["severity"] == "critical"
    assert violations[0].metadata["expected_sha256"] == _sha(PNG)
    assert not [e for e in audit.events if e.action == "storage.evidence.downloaded"]


async def test_package_has_files_manifest_readme_and_timeline(
    client: AsyncClient, timeline: InMemoryTimeline
) -> None:
    stored = await _store(
        client, 7, {"screenshot": (PNG, "image/png"), "html": (HTML, "text/html")}
    )
    eid = stored["evidence_id"]
    at = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    timeline.events[("evidence", eid)] = [
        TimelineEntry(
            occurred_at=at, action="storage.evidence.stored", outcome="success", service="storage"
        )
    ]

    res = await client.get(f"/evidences/{eid}/package", headers=_user(7))

    assert res.status_code == 200
    assert res.headers["content-type"] == "application/zip"
    assert "x-content-sha256" not in res.headers
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        assert set(zf.namelist()) == {
            "screenshot.png",
            "html.html",
            "manifest.json",
            "README.txt",
            "linha-do-tempo.json",
            "relatorio.pdf",
            "relatorio.pdf.sha256",
        }
        assert zf.read("screenshot.png") == PNG
        pdf = zf.read("relatorio.pdf")
        assert pdf.startswith(b"%PDF-")
        assert _sha(pdf) in zf.read("relatorio.pdf.sha256").decode()
        assert _sha(zf.read("manifest.json")) == stored["manifest_sha256"]
        readme = zf.read("README.txt").decode()
        assert _sha(PNG) in readme
        assert "sha256sum manifest.json" in readme
        assert "Get-FileHash" in readme
        events = json.loads(zf.read("linha-do-tempo.json"))["events"]
        assert [e["action"] for e in events] == ["storage.evidence.stored"]

    audit_res = await client.get(f"/evidences/{eid}/audit", headers=_user(7))
    assert audit_res.json() == [
        {
            "occurred_at": "2026-12-07T12:00:00Z",
            "service": "storage",
            "action": "storage.evidence.stored",
            "outcome": "success",
        }
    ]


async def test_public_verification_by_hash_and_by_file(
    client: AsyncClient, audit: InMemoryAuditLogger
) -> None:
    stored = await _store(client, 7, {"screenshot": (PNG, "image/png")})

    by_hash = await client.post("/verify", json={"sha256": _sha(PNG).upper()}, headers=INTERNAL)
    by_manifest = await client.post(
        "/verify", json={"sha256": stored["manifest_sha256"]}, headers=INTERNAL
    )
    by_file = await client.post(
        "/verify",
        content=PNG,
        headers={**INTERNAL, "Content-Type": "application/octet-stream"},
    )
    unknown = await client.post("/verify", json={"sha256": "0" * 64}, headers=INTERNAL)

    assert by_hash.json() == {
        "found": True,
        "registered_at": stored["created_at"],
        "kind": "screenshot",
    }
    assert by_manifest.json()["kind"] == "manifest"
    assert by_file.json()["found"] is True
    assert unknown.json() == {"found": False}
    # Nunca o dono nem o id da prova
    assert "user" not in by_hash.text
    assert stored["evidence_id"] not in by_hash.text
    requested = [e for e in audit.events if e.action == "storage.verify.requested"]
    assert [e.metadata for e in requested] == [
        {"found": True, "method": "hash"},
        {"found": True, "method": "hash"},
        {"found": True, "method": "file"},
        {"found": False, "method": "hash"},
    ]
    assert all(e.actor_id is None for e in requested)


async def test_public_verification_rejects_bad_input(client: AsyncClient) -> None:
    cases = [
        ({"json": {"sha256": "xyz"}}, 422),
        ({"json": {"sha256": "a" * 64, "extra": 1}}, 422),
        ({"content": b"", "headers": {"Content-Type": "application/octet-stream"}}, 422),
        ({"content": b"x", "headers": {"Content-Type": "text/plain"}}, 415),
    ]
    for kwargs, status in cases:
        headers = {**INTERNAL, **kwargs.pop("headers", {})}
        res = await client.post("/verify", headers=headers, **kwargs)
        assert res.status_code == status, (kwargs, res.text)
    assert (await client.post("/verify", json={"sha256": "a" * 64})).status_code == 401
