"""Perfil minimizado para o relatório e composição do PDF do registro."""

from datetime import UTC, datetime
from io import BytesIO
from re import fullmatch
from typing import Any
from xml.sax.saxutils import escape

import httpx
from PIL import Image
from pydantic import SecretStr
from reportlab.lib.colors import HexColor  # type: ignore[import-untyped]
from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped]
from reportlab.lib.styles import ParagraphStyle  # type: ignore[import-untyped]
from reportlab.platypus import (  # type: ignore[import-untyped]
    Flowable,
    HRFlowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
)
from reportlab.platypus import Image as PdfImage
from starlette.concurrency import run_in_threadpool

from storage_service.domain import (
    CaptureSource,
    Evidence,
    EvidenceKind,
    ReportProfileUnavailableError,
)
from storage_service.ports import ReportAuthor
from veriditi_common.security import (
    INTERNAL_TOKEN_HEADER,
    TENANT_ID_HEADER,
    TENANT_ROLE_HEADER,
    USER_EMAIL_HEADER,
    USER_ID_HEADER,
)

INK = HexColor("#152840")
MUTED = HexColor("#44566d")
LINE = HexColor("#dbe4ed")
MAX_IMAGE_PIXELS = 16_000_000
IMAGE_SIZE = (1100, 620)
TITLE = ParagraphStyle(
    "ReportTitle", fontName="Helvetica-Bold", fontSize=22, leading=26, textColor=INK, spaceAfter=15
)
SECTION = ParagraphStyle(
    "ReportSection",
    fontName="Helvetica-Bold",
    fontSize=12,
    leading=15,
    textColor=INK,
    spaceBefore=10,
    spaceAfter=6,
    keepWithNext=True,
)
BODY = ParagraphStyle(
    "ReportBody", fontSize=10, leading=13, textColor=INK, spaceAfter=5, splitLongWords=True
)
HASH = ParagraphStyle(
    "ReportHash", fontName="Courier", fontSize=8, leading=11, textColor=MUTED, spaceAfter=6
)


class AuthReportProfile:
    def __init__(self, client: httpx.AsyncClient, base_url: str, token: SecretStr) -> None:
        self._client = client
        self._endpoint = f"{base_url.rstrip('/')}/me"
        self._token = token

    async def __call__(self, user_id: int, email: str) -> ReportAuthor:
        try:
            response = await self._client.get(
                self._endpoint,
                headers={
                    INTERNAL_TOKEN_HEADER: self._token.get_secret_value(),
                    USER_ID_HEADER: str(user_id),
                    USER_EMAIL_HEADER: email,
                    TENANT_ID_HEADER: str(user_id),
                    TENANT_ROLE_HEADER: "admin",
                },
                timeout=3.0,
            )
            response.raise_for_status()
            profile = response.json()
            name, masked = profile["name"], profile["cpf_masked"]
            if (
                profile["id"] != user_id
                or not isinstance(name, str)
                or not isinstance(masked, str)
                or not fullmatch(r"\*{3}\.\d{3}\.\d{3}-\*{2}", masked)
            ):
                raise ValueError("perfil inválido")
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            raise ReportProfileUnavailableError() from None
        return ReportAuthor(name, masked)


async def render_report(
    evidence: Evidence,
    final_url: str,
    author: ReportAuthor | None,
    screenshot: bytes | None,
) -> bytes:
    return await run_in_threadpool(_render_pdf, evidence, final_url, author, screenshot)


def _preview(screenshot: bytes | None) -> PdfImage | None:
    if screenshot is None:
        return None
    try:
        with Image.open(BytesIO(screenshot), formats=("PNG", "JPEG", "WEBP")) as image:
            if image.width * image.height > MAX_IMAGE_PIXELS:
                return None
            image.thumbnail(IMAGE_SIZE)
            raster = BytesIO()
            image.convert("RGB").save(raster, format="JPEG", quality=85)
            raster.seek(0)
            scale = min(1, 495 / image.width, 200 / image.height)
            return PdfImage(
                raster, width=image.width * scale, height=image.height * scale, hAlign="LEFT"
            )
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _draw_page(canvas: Any, document: Any) -> None:
    width, height = A4
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica-Bold", 9)
    canvas.drawString(document.leftMargin, height - 31, "VERIDITI  /  REGISTRO DE PROVA DIGITAL")
    canvas.setStrokeColor(LINE)
    canvas.line(document.leftMargin, height - 40, width - document.rightMargin, height - 40)
    canvas.line(document.leftMargin, 37, width - document.rightMargin, 37)
    canvas.setFont("Helvetica", 9)
    canvas.drawString(document.leftMargin, 23, "Relatório de integridade da prova")
    canvas.drawRightString(width - document.rightMargin, 23, f"Página {document.page}")


def _render_pdf(
    evidence: Evidence,
    final_url: str,
    author: ReportAuthor | None,
    screenshot: bytes | None,
) -> bytes:
    content = BytesIO()
    document = SimpleDocTemplate(
        content,
        pagesize=A4,
        title="Relatório do registro de prova",
        author="Veriditi",
        leftMargin=42,
        rightMargin=42,
        topMargin=61,
        bottomMargin=49,
        invariant=1,
    )
    duration = (evidence.finished_at - evidence.started_at).total_seconds()
    screenshot_file = evidence.file(EvidenceKind.SCREENSHOT)
    fields = [
        ("Título", evidence.title or "Registro de prova"),
        ("ID do registro", str(evidence.capture_id)),
        ("ID da prova", str(evidence.id)),
        ("Usuário responsável", author.name if author else f"ID {evidence.created_by_user_id}"),
        ("CPF", author.cpf_masked if author else "Disponível no relatório avulso do autor"),
        ("Início (UTC)", _instant(evidence.started_at)),
        ("Fim (UTC)", _instant(evidence.finished_at)),
        ("Duração", f"{duration:.3f} s"),
        *(
            [
                ("Origem da mídia", "Aba compartilhada pela pessoa"),
                ("URL inicial declarada", evidence.url),
                ("Horários da captura", "Informados pelo navegador da pessoa"),
                ("Armazenamento no Veridit (UTC)", _instant(evidence.created_at)),
            ]
            if evidence.capture_source is CaptureSource.INTERACTIVE
            else [
                ("Site da imagem", evidence.url if screenshot_file else "Sem imagem no registro"),
                ("URL navegada", final_url),
            ]
        ),
    ]
    flow: list[Flowable] = [Paragraph("Relatório do registro de prova", TITLE)]
    for label, value in fields:
        flow.append(Paragraph(f"<b>{label}</b>: {escape(value)}", BODY))

    flow.append(Paragraph("Imagem capturada", SECTION))
    preview = _preview(screenshot)
    if preview is not None:
        flow.append(preview)
    elif screenshot_file:
        flow.append(Paragraph("A imagem original acompanha o pacote da prova.", BODY))
    else:
        flow.append(Paragraph("O registro não contém captura de tela.", BODY))

    flow.extend(
        [
            Paragraph("Integridade dos arquivos", SECTION),
            Paragraph("SHA-256 da prova (manifesto)", BODY),
            Paragraph(evidence.manifest_sha256, HASH),
        ]
    )
    for file in evidence.files:
        name = escape(file.object_key.rsplit("/", 1)[-1])
        flow.append(
            KeepTogether(
                [
                    HRFlowable(
                        width="100%", thickness=0.5, color=LINE, spaceBefore=2, spaceAfter=4
                    ),
                    Paragraph(f"<b>{name}</b> · {file.size_bytes} bytes", BODY),
                    Paragraph(file.sha256, HASH),
                ]
            )
        )

    flow.append(
        Paragraph(
            "O SHA-256 deste PDF está no cabeçalho X-Content-SHA256 do download e no arquivo "
            "relatorio.pdf.sha256 do pacote.",
            BODY,
        )
    )
    document.build(flow, onFirstPage=_draw_page, onLaterPages=_draw_page)
    return content.getvalue()


def _instant(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(sep=" ", timespec="milliseconds").replace("+00:00", "")
