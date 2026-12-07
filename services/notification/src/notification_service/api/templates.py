"""Preview dos templates em dev (#33): GET /internal/templates/{name}/preview"""

from typing import Annotated, Literal

from fastapi import HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, PlainTextResponse

from notification_service.adapters.jinja_renderer import JinjaEmailRenderer
from notification_service.preview import SAMPLES
from notification_service.registry import TemplateRegistry
from veriditi_common.security import internal_router

router = internal_router(tags=["templates"])


@router.get("/templates/{name}/preview", response_model=None)
async def preview(
    name: str,
    request: Request,
    fmt: Annotated[Literal["html", "txt"], Query(alias="format")] = "html",
) -> HTMLResponse | PlainTextResponse:
    """Renderiza o template com dados de exemplo; desligado fora de dev (TEMPLATE_PREVIEW)"""
    if not request.app.state.settings.template_preview or name not in SAMPLES:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    registry: TemplateRegistry = request.app.state.registry
    renderer: JinjaEmailRenderer = request.app.state.renderer
    email = renderer.render(name, registry.parse(name, SAMPLES[name]))
    if fmt == "txt":
        return PlainTextResponse(f"Assunto: {email.subject}\n\n{email.text}")
    return HTMLResponse(email.html)
