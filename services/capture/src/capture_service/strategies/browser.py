"""Peças comuns das estratégias com navegador (#30, #31): Chromium, metadados e login"""

import asyncio
import re
import socket
from datetime import UTC, datetime
from typing import Any, Final
from urllib.parse import urlsplit

from playwright.async_api import (
    Browser,
    Page,
    Playwright,
    Request,
    Response,
    ViewportSize,
    async_playwright,
)

from capture_service.domain import CaptureDevice

DESKTOP_VIEWPORT: Final[ViewportSize] = {"width": 1366, "height": 768}
MOBILE_DEVICE: Final = "Pixel 7"
MAX_REQUESTS: Final = 200
MAX_URL_IN_DETAILS: Final = 500

# Caminhos e hosts típicos de tela de login: a captura de uma página fechada não é a prova
_LOGIN_PATH = re.compile(
    r"/(login|logon|signin|sign-in|sign_in|entrar|acessar|auth|accounts/login|session/new)"
    r"(/|\?|$|\.)",
    re.IGNORECASE,
)
_LOGIN_HOST = re.compile(r"^(login|accounts|auth|signin|sso)\.", re.IGNORECASE)


def local_egress_ip() -> str:
    """IP da interface de saída (sem enviar pacote); atrás de NAT, configure o público"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            sock.connect(("192.0.2.1", 9))
            return str(sock.getsockname()[0])
        except OSError:
            return "127.0.0.1"


def asks_for_login(requested: str, final: str, status: int | None) -> bool:
    """Redirecionou para uma tela de login, ou o site respondeu 401"""
    if status == 401:
        return True
    if final == requested:
        return False
    parts = urlsplit(final)
    moved_host = urlsplit(requested).hostname != parts.hostname
    return bool(_LOGIN_PATH.search(parts.path)) or (
        moved_host and bool(_LOGIN_HOST.match(parts.hostname or ""))
    )


def tls_details(security: dict[str, Any] | None) -> dict[str, Any] | None:
    """Emissor, assunto e validade do certificado que o Chromium aceitou (HTTPS)"""
    if not security:
        return None

    def instant(value: Any) -> str | None:
        if not isinstance(value, int | float):
            return None
        return datetime.fromtimestamp(value, UTC).isoformat()

    return {
        "protocol": security.get("protocol"),
        "subject": security.get("subjectName"),
        "issuer": security.get("issuer"),
        "valid_from": instant(security.get("validFrom")),
        "valid_to": instant(security.get("validTo")),
    }


def context_options(
    playwright: Playwright, device: CaptureDevice, desktop_viewport: ViewportSize
) -> dict[str, Any]:
    """Celular emulado ou desktop; sem service worker e sem download, só a página"""
    base: dict[str, Any] = (
        dict(playwright.devices[MOBILE_DEVICE])
        if device is CaptureDevice.MOBILE
        else {"viewport": desktop_viewport}
    )
    return {**base, "service_workers": "block", "accept_downloads": False, "locale": "pt-BR"}


class BrowserProvider:
    """Abre o Chromium na 1ª captura e o reaproveita; `close` no fim do worker"""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None

    async def browser(self) -> tuple[Playwright, Browser]:
        async with self._lock:
            if self._browser is None or not self._browser.is_connected():
                if self._playwright is None:
                    self._playwright = await async_playwright().start()
                self._browser = await self._playwright.chromium.launch(headless=True)
            assert self._playwright is not None
            return self._playwright, self._browser

    async def close(self) -> None:
        if self._browser is not None:
            await self._browser.close()
        if self._playwright is not None:
            await self._playwright.stop()


class RequestLog:
    """Requisições feitas pela página (até 200), para o manifest"""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.total = 0
        self._index: dict[int, dict[str, Any]] = {}

    def attach(self, page: Page) -> None:
        page.on("request", self.on_request)
        page.on("response", self.on_response)

    def on_request(self, request: Request) -> None:
        self.total += 1
        if len(self.entries) >= MAX_REQUESTS:
            return
        entry = {
            "method": request.method,
            "url": request.url[:MAX_URL_IN_DETAILS],
            "type": request.resource_type,
            "status": None,
        }
        self.entries.append(entry)
        self._index[id(request)] = entry

    def on_response(self, response: Response) -> None:
        entry = self._index.get(id(response.request))
        if entry is not None:
            entry["status"] = response.status


async def page_details(page: Page, response: Response | None, log: RequestLog) -> dict[str, Any]:
    """URL final, status, título, servidor, TLS e requisições, para o manifest"""
    security = await response.security_details() if response is not None else None
    server = await response.server_addr() if response is not None else None
    return {
        "final_url": page.url,
        "http_status": response.status if response is not None else None,
        "page_title": await page.title(),
        "server_ip": server["ipAddress"] if server else None,
        "tls": tls_details(dict(security) if security else None),
        "viewport": page.viewport_size,
        # Relógio do worker, sincronizado por NTP no host
        "clock": "utc-ntp",
        "requests": log.entries,
        "requests_total": log.total,
    }
