import io
import zipfile

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image
from pydantic import SecretStr
from pypdf import PdfReader

from storage_service.adapters.memory_store import InMemoryObjectStore
from storage_service.adapters.report import AuthReportProfile
from storage_service.domain import ReportProfileUnavailableError
from veriditi_common.audit import InMemoryAuditLogger

from .test_queries import HTML, _sha, _store, _user
from .test_s2_109_tenant import ORG, _in_org, _org_evidence


def _text(content: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)


def _image() -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (420, 240), color="#dbe4ed").save(data, format="PNG")
    return data.getvalue()


async def test_report_shows_capture_metadata_and_matches_pdf_in_owners_zip(
    client: httpx.AsyncClient, audit: InMemoryAuditLogger
) -> None:
    screenshot = _image()
    stored = await _store(
        client,
        7,
        {"screenshot": (screenshot, "image/png"), "html": (HTML, "text/html")},
        title="Prova de <referência> & consulta",
        details={"final_url": "https://exemplo.com.br/destino?um=1&dois=2"},
    )
    eid = stored["evidence_id"]
    evidence = f"/evidences/{eid}"
    result = await client.get(f"{evidence}/report", headers=_user(7))

    assert result.status_code == 200
    assert result.headers["content-type"] == "application/pdf"
    assert result.headers["x-content-sha256"] == _sha(result.content)
    assert (
        result.headers["content-disposition"]
        == f'attachment; filename="veriditi-{eid}-relatorio.pdf"'
    )
    assert result.headers["cache-control"] == "private, no-store"
    text = _text(result.content)
    for field in (
        "Prova de <referência> & consulta",
        "Autora 7",
        "***.123.456-**",
        stored["capture_id"],
        eid,
        "2026-12-07 11:59:50.000",
        "2026-12-07 11:59:58.000",
        "8.000 s",
        "https://exemplo.com.br/noticia",
        "https://exemplo.com.br/destino?um=1&dois=2",
        f"screenshot.png · {len(screenshot)} bytes",
        f"html.html · {len(HTML)} bytes",
        _sha(screenshot),
        _sha(HTML),
        stored["manifest_sha256"],
    ):
        assert field in text
    assert "12345678901" not in text
    assert any(page.images for page in PdfReader(io.BytesIO(result.content)).pages)

    bundle = await client.get(f"{evidence}/package", headers=_user(7))
    assert bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert archive.read("relatorio.pdf") == result.content
        assert (
            archive.read("relatorio.pdf.sha256").decode()
            == f"{_sha(result.content)}  relatorio.pdf\n"
        )

    reports = [
        event for event in audit.events if event.action == "storage.evidence.report_generated"
    ]
    assert [
        (event.actor_id, event.tenant_id, event.resource_id, event.metadata["sha256"])
        for event in reports
    ] == [(7, 7, eid, _sha(result.content))] * 2


async def test_other_member_in_same_organization_gets_only_technical_report(
    client: httpx.AsyncClient,
) -> None:
    stored = await _org_evidence(client)
    evidence = f"/evidences/{stored['evidence_id']}"
    assert (await client.get(f"{evidence}/report", headers=_in_org(7))).status_code == 200

    admin = _in_org(9, ORG, "admin")
    other = await client.get(f"{evidence}/report", headers=admin)
    assert other.status_code == 404
    bundle = await client.get(f"{evidence}/package", headers=admin)
    assert bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        report = archive.read("relatorio.pdf")
    text = _text(report)
    assert "ID 7" in text
    assert "Autora 7" not in text
    assert "***.123.456-**" not in text


async def test_zip_stays_available_when_auth_cannot_supply_the_profile(
    client: httpx.AsyncClient, app: FastAPI
) -> None:
    async def offline(_user_id: int, _email: str) -> None:
        raise ReportProfileUnavailableError()

    stored = await _org_evidence(client)
    app.state.report_profile = offline
    evidence = f"/evidences/{stored['evidence_id']}"
    author = _in_org(7)
    assert (await client.get(f"{evidence}/report", headers=author)).status_code == 503
    bundle = await client.get(f"{evidence}/package", headers=author)
    assert bundle.status_code == 200
    with zipfile.ZipFile(io.BytesIO(bundle.content)) as archive:
        assert "Disponível no relatório avulso do autor" in _text(archive.read("relatorio.pdf"))


async def test_tampered_screenshot_is_rejected_before_report_delivery(
    client: httpx.AsyncClient, store: InMemoryObjectStore, audit: InMemoryAuditLogger
) -> None:
    stored = await _store(client, 7, {"screenshot": (_image(), "image/png")})
    key = next(key for key in store.objects if key.endswith("screenshot.png"))
    store.tamper(key, _image() + b"alterada")
    result = await client.get(f"/evidences/{stored['evidence_id']}/report", headers=_user(7))
    assert result.status_code == 409
    assert all(event.action != "storage.evidence.report_generated" for event in audit.events)


@pytest.mark.parametrize("cpf", ["***.123.456-**", "12345678901"])
async def test_auth_adapter_only_accepts_masked_cpf(cpf: str) -> None:
    def auth(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/me"
        assert request.headers["X-Internal-Token"] == "token-de-teste"
        assert request.headers["X-User-Id"] == request.headers["X-Tenant-Id"] == "7"
        return httpx.Response(200, json={"id": 7, "name": "Autora 7", "cpf_masked": cpf})

    async with httpx.AsyncClient(transport=httpx.MockTransport(auth)) as client:
        lookup = AuthReportProfile(client, "http://auth", SecretStr("token-de-teste"))
        if cpf.startswith("***"):
            assert (await lookup(7, "u7@example.com")).cpf_masked == cpf
        else:
            with pytest.raises(ReportProfileUnavailableError):
                await lookup(7, "u7@example.com")
