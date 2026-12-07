"""Preview dos templates em dev (#33)"""

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from notification_service.catalog import build_registry
from notification_service.config import Settings
from notification_service.preview import SAMPLES


@pytest.fixture
def preview_on(app: FastAPI, settings: Settings) -> None:
    app.state.settings = settings.model_copy(update={"template_preview": True})


def test_every_template_has_a_valid_sample() -> None:
    registry = build_registry()
    assert set(SAMPLES) == set(registry.names)
    for name, data in SAMPLES.items():
        registry.parse(name, data)


@pytest.mark.usefixtures("preview_on")
@pytest.mark.parametrize("name", sorted(SAMPLES))
async def test_preview_renders_html_and_text(
    client: AsyncClient, auth_headers: dict[str, str], name: str
) -> None:
    html = await client.get(f"/internal/templates/{name}/preview", headers=auth_headers)
    text = await client.get(f"/internal/templates/{name}/preview?format=txt", headers=auth_headers)

    assert html.status_code == 200
    assert html.headers["content-type"].startswith("text/html")
    assert "<!DOCTYPE html>" in html.text
    assert text.status_code == 200
    assert text.text.startswith("Assunto: ")
    assert "Equipe Veriditi" in text.text


@pytest.mark.usefixtures("preview_on")
async def test_preview_of_unknown_template_is_404(
    client: AsyncClient, auth_headers: dict[str, str]
) -> None:
    res = await client.get("/internal/templates/nao_existe/preview", headers=auth_headers)
    assert res.status_code == 404


async def test_preview_is_off_by_default(client: AsyncClient, auth_headers: dict[str, str]) -> None:
    res = await client.get("/internal/templates/welcome/preview", headers=auth_headers)
    assert res.status_code == 404


@pytest.mark.usefixtures("preview_on")
async def test_preview_requires_the_internal_token(client: AsyncClient) -> None:
    res = await client.get("/internal/templates/welcome/preview")
    assert res.status_code == 401
