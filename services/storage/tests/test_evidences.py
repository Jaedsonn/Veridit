"""POST /internal/evidences (#27): hash em streaming, manifest canônico e nada gravado em erro"""

import hashlib
import json
import uuid
from typing import Any

from httpx import AsyncClient
from sqlalchemy import func, select

from storage_service.adapters.memory_store import InMemoryObjectStore
from storage_service.config import MIB
from storage_service.models import EvidenceFileRecord, EvidenceRecord
from veriditi_common.audit import AuditOutcome, InMemoryAuditLogger
from veriditi_common.db import Database
from veriditi_common.security import INTERNAL_TOKEN_HEADER

TOKEN = "test-internal-token-0123456789"
INTERNAL = {INTERNAL_TOKEN_HEADER: TOKEN}
CAPTURE_ID = uuid.UUID("0b1f5e8a-6f53-4c55-9d43-1d2b9a6c7e10")
PNG = b"\x89PNG\r\n\x1a\n" + b"tela" * 1000
HTML = b"<!doctype html><title>Pagina</title><p>Conteudo capturado</p>"

# Uma parte do multipart: (nome do arquivo, bytes, content-type, headers extras)
Part = tuple[str, bytes, str, dict[str, str]]


def _metadata(**overrides: Any) -> dict[str, Any]:
    return {
        "capture_id": str(CAPTURE_ID),
        "tenant_id": 7,
        "created_by_user_id": 7,
        "url": "https://exemplo.com.br/noticia?id=1",
        "started_at": "2026-12-07T11:59:50.123456Z",
        "finished_at": "2026-12-07T11:59:58Z",
        "user_agent": "Mozilla/5.0 (Veriditi Capture)",
        "egress_ip": "203.0.113.20",
        **overrides,
    }


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _part(data: bytes, content_type: str, sha256: str | None = None) -> Part:
    headers = {"X-Content-SHA256": sha256} if sha256 else {}
    return ("arquivo", data, content_type, headers)


async def _post(
    client: AsyncClient,
    files: dict[str, Part] | list[tuple[str, Part]] | None = None,
    metadata: dict[str, Any] | None = None,
) -> Any:
    if files is None:
        files = {"screenshot": _part(PNG, "image/png"), "html": _part(HTML, "text/html")}
    return await client.post(
        "/internal/evidences",
        data={"metadata": json.dumps(metadata or _metadata())},
        files=files,
        headers=INTERNAL,
    )


async def _count(db: Database, model: type[EvidenceRecord] | type[EvidenceFileRecord]) -> int:
    async with db.engine.connect() as conn:
        return int((await conn.execute(select(func.count()).select_from(model))).scalar_one())


async def test_stores_files_manifest_and_metadata(
    client: AsyncClient, store: InMemoryObjectStore, db: Database, audit: InMemoryAuditLogger
) -> None:
    res = await _post(client)

    assert res.status_code == 201, res.text
    body = res.json()
    files = {f["kind"]: f for f in body["files"]}
    assert set(files) == {"screenshot", "html", "manifest"}
    assert files["screenshot"]["sha256"] == _sha(PNG)
    assert files["screenshot"]["size_bytes"] == len(PNG)
    assert files["html"]["sha256"] == _sha(HTML)
    assert body["capture_id"] == str(CAPTURE_ID)
    assert body["retention_until"].startswith("2031-12-06")

    prefix = f"tenants/7/{CAPTURE_ID}"
    assert store.latest(f"{prefix}/screenshot.png") == PNG
    assert store.latest(f"{prefix}/html.html") == HTML
    manifest_bytes = store.latest(f"{prefix}/manifest.json")
    # O hash da prova é o SHA-256 dos bytes guardados: qualquer pessoa recalcula
    assert body["manifest_sha256"] == _sha(manifest_bytes)
    assert files["manifest"]["sha256"] == body["manifest_sha256"]

    manifest = json.loads(manifest_bytes)
    assert manifest_bytes == json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    assert manifest["evidence_id"] == body["evidence_id"]
    assert manifest["url"] == "https://exemplo.com.br/noticia?id=1"
    assert manifest["started_at"] == "2026-12-07T11:59:50.123456Z"
    assert manifest["finished_at"] == "2026-12-07T11:59:58.000000Z"
    assert manifest["stored_at"] == "2026-12-07T12:00:00.000000Z"
    assert manifest["user_agent"] == "Mozilla/5.0 (Veriditi Capture)"
    assert manifest["egress_ip"] == "203.0.113.20"
    assert manifest["system_version"] == "0.1.0-test"
    assert manifest["files"] == [
        {
            "kind": "html",
            "name": "html.html",
            "content_type": "text/html",
            "size_bytes": len(HTML),
            "sha256": _sha(HTML),
        },
        {
            "kind": "screenshot",
            "name": "screenshot.png",
            "content_type": "image/png",
            "size_bytes": len(PNG),
            "sha256": _sha(PNG),
        },
    ]
    # O manifest registra o dono e o autor (#109), protegidos pelo hash da prova. Ele só sai para
    # membros do tenant; a verificação pública não o devolve
    assert (manifest["tenant_id"], manifest["created_by_user_id"]) == (7, 7)

    assert await _count(db, EvidenceRecord) == 1
    assert await _count(db, EvidenceFileRecord) == 3
    stored = [e for e in audit.events if e.action == "storage.evidence.stored"]
    assert len(stored) == 1
    assert stored[0].outcome is AuditOutcome.SUCCESS
    assert stored[0].actor_id == 7
    assert stored[0].resource_id == body["evidence_id"]
    assert stored[0].metadata["manifest_sha256"] == body["manifest_sha256"]
    assert stored[0].metadata["files"] == {
        "screenshot": _sha(PNG),
        "html": _sha(HTML),
        "manifest": body["manifest_sha256"],
    }


async def test_large_file_goes_in_parts_and_hash_matches(
    client: AsyncClient, store: InMemoryObjectStore
) -> None:
    video = bytes(range(256)) * (11 * MIB // 256)

    res = await _post(client, {"video": _part(video, "video/webm", _sha(video))})

    assert res.status_code == 201, res.text
    upload = next(u for u in store.uploads if u.key.endswith("video.webm"))
    # Partes de 5 MiB (a menor que o S3 aceita) e a última com o resto
    assert [len(p) for p in upload.parts] == [5 * MIB, 5 * MIB, MIB]
    assert res.json()["files"][0]["sha256"] == _sha(video)


async def test_declared_hash_is_case_insensitive(client: AsyncClient) -> None:
    res = await _post(client, {"html": _part(HTML, "text/html", _sha(HTML).upper())})
    assert res.status_code == 201, res.text


async def test_hash_mismatch_is_422_and_nothing_is_stored(
    client: AsyncClient, store: InMemoryObjectStore, db: Database, audit: InMemoryAuditLogger
) -> None:
    files = {
        "screenshot": _part(PNG, "image/png", _sha(PNG)),
        "html": _part(HTML, "text/html", _sha(b"outro conteudo")),
    }

    res = await _post(client, files)

    assert res.status_code == 422
    assert res.json()["detail"]["code"] == "hash_mismatch"
    assert store.objects == {}
    assert [u.state for u in store.uploads] == ["aborted", "aborted"]
    assert await _count(db, EvidenceRecord) == 0
    failed = [e for e in audit.events if e.action == "storage.evidence.stored"]
    assert [e.outcome for e in failed] == [AuditOutcome.FAILURE]
    assert failed[0].metadata == {"reason": "hash_mismatch", "kind": "html", "sha256": _sha(HTML)}


async def test_requires_the_internal_token(client: AsyncClient) -> None:
    res = await client.post(
        "/internal/evidences",
        data={"metadata": json.dumps(_metadata())},
        files={"html": _part(HTML, "text/html")},
    )
    assert res.status_code == 401


async def test_same_capture_twice_is_409(client: AsyncClient, store: InMemoryObjectStore) -> None:
    assert (await _post(client)).status_code == 201

    again = await _post(client)

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "evidence_exists"
    # A segunda tentativa nem chega a abrir envio no bucket
    assert len(store.uploads) == 2


async def test_rejects_invalid_uploads_without_storing(
    client: AsyncClient, store: InMemoryObjectStore, db: Database
) -> None:
    cases: list[tuple[Any, dict[str, Any] | None, str]] = [
        ({"manifest": _part(b"{}", "application/json")}, None, "manifest"),
        ({"pdf": _part(b"%PDF", "application/pdf")}, None, "desconhecido"),
        ({"screenshot": _part(PNG, "image/gif")}, None, "não aceito"),
        ({"html": _part(b"", "text/html")}, None, "vazio"),
        ({"html": _part(HTML, "text/html", "xyz")}, None, "X-Content-SHA256"),
        (
            [("html", _part(HTML, "text/html")), ("html", _part(HTML, "text/html"))],
            None,
            "mais de uma vez",
        ),
        ({"html": _part(HTML, "text/html")}, _metadata(tenant_id=0), "tenant_id"),
        ({"html": _part(HTML, "text/html")}, _metadata(url="ftp://x"), "url"),
        (
            {"html": _part(HTML, "text/html")},
            _metadata(finished_at="2026-12-07T11:00:00Z"),
            "metadata",
        ),
        ({"html": _part(HTML, "text/html")}, _metadata(started_at="2026-12-07T11:59:50"), "start"),
        ({"html": _part(HTML, "text/html")}, {**_metadata(), "extra": 1}, "extra"),
    ]
    for files, metadata, message in cases:
        res = await _post(client, files, metadata)
        assert res.status_code == 422, (files, res.text)
        assert res.json()["detail"]["code"] == "invalid_evidence"
        assert message in res.json()["detail"]["message"], res.text

    assert store.objects == {}
    assert all(u.state == "aborted" for u in store.uploads)
    assert await _count(db, EvidenceRecord) == 0


async def test_metadata_must_come_first_and_only_once(client: AsyncClient) -> None:
    boundary = "fronteira"

    def body(*parts: tuple[str, str, bytes]) -> bytes:
        out = b""
        for name, ctype, data in parts:
            out += (
                (
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                    f'filename="f"\r\nContent-Type: {ctype}\r\n\r\n'
                ).encode()
                + data
                + b"\r\n"
            )
        return out + f"--{boundary}--\r\n".encode()

    meta = json.dumps(_metadata()).encode()
    headers = {**INTERNAL, "Content-Type": f"multipart/form-data; boundary={boundary}"}
    for content, message in [
        (body(("html", "text/html", HTML), ("metadata", "application/json", meta)), "antes"),
        (body(("metadata", "application/json", meta), ("metadata", "x", meta)), "mais de uma"),
        (body(("html", "text/html", HTML)), "antes"),
        (body(), "Faltou"),
        (body(("metadata", "application/json", meta)), "ao menos um arquivo"),
        (body(("metadata", "application/json", b"{nao json")), "metadata"),
        (body(("metadata", "application/json", b"x" * (97 * 1024))), "96 KiB"),
        (f"--{boundary}\r\nlixo sem headers".encode(), "malformado"),
    ]:
        res = await client.post("/internal/evidences", content=content, headers=headers)
        assert res.status_code == 422, (message, res.text)
        assert message in res.json()["detail"]["message"]


async def test_truncated_body_aborts_the_open_upload(
    client: AsyncClient, store: InMemoryObjectStore
) -> None:
    boundary = "fronteira"
    meta = json.dumps(_metadata()).encode()
    content = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n'.encode()
        + meta
        + f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="html"; '
        f'filename="p.html"\r\nContent-Type: text/html\r\n\r\n'.encode()
        + HTML
    )
    res = await client.post(
        "/internal/evidences",
        content=content,
        headers={**INTERNAL, "Content-Type": f"multipart/form-data; boundary={boundary}"},
    )

    assert res.status_code == 422
    assert "meio de um arquivo" in res.json()["detail"]["message"]
    assert [u.state for u in store.uploads] == ["aborted"]


async def test_not_multipart_is_415(client: AsyncClient) -> None:
    res = await client.post("/internal/evidences", json=_metadata(), headers=INTERNAL)
    assert res.status_code == 415
    assert res.json()["detail"]["code"] == "unsupported_media_type"


async def test_file_above_the_limit_is_413(client: AsyncClient, store: InMemoryObjectStore) -> None:
    video = b"\0" * (16 * MIB + 1)

    res = await _post(client, {"video": _part(video, "video/mp4")})

    assert res.status_code == 413
    assert res.json()["detail"]["code"] == "file_too_large"
    assert [u.state for u in store.uploads] == ["aborted"]
    assert store.objects == {}


async def test_object_store_down_is_503_and_aborts(
    client: AsyncClient, store: InMemoryObjectStore, db: Database
) -> None:
    store.down = True

    res = await _post(client)

    assert res.status_code == 503
    assert res.json()["detail"]["code"] == "object_store_unavailable"
    assert [u.state for u in store.uploads] == ["aborted"]
    assert await _count(db, EvidenceRecord) == 0


async def test_browser_details_go_into_the_manifest(
    client: AsyncClient, store: InMemoryObjectStore
) -> None:
    details = {"final_url": "https://exemplo.com.br/x", "http_status": 200, "requests_total": 3}

    res = await _post(client, {"html": _part(HTML, "text/html")}, _metadata(details=details))

    assert res.status_code == 201, res.text
    manifest = json.loads(store.latest(f"tenants/7/{CAPTURE_ID}/manifest.json"))
    assert manifest["details"] == details

    too_big = _metadata(capture_id=str(uuid.uuid4()), details={"x": "a" * (65 * 1024)})
    res = await _post(client, {"html": _part(HTML, "text/html")}, too_big)
    assert res.status_code == 422
