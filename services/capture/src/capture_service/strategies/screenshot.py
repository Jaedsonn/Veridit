"""Captura de tela com Chromium headless (RF13, #30)

Um navegador por worker e um contexto novo por captura (cookies e cache isolados). A página
é aberta como alguém a veria: banners de cookies não são clicados. Antes do print, espera a
rede ficar ociosa (até 30 s), rola a página para carregar o *lazy loading* e aguarda 2 s.
Sai um PNG da página inteira, o HTML do DOM e os metadados que vão para o manifest.
"""

import asyncio
import contextlib
import re
import socket
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Final
from urllib.parse import urlsplit

from playwright.async_api import (
    Browser,
    Page,
    Playwright,
    Request,
    Response,
    async_playwright,
)
from playwright.async_api import (
    TimeoutError as PlaywrightTimeoutError,
)

from capture_service.domain import CaptureDevice, CaptureRejectedError, CaptureType
from capture_service.ports import CapturedFile, CaptureJob, CaptureResult

DESKTOP_VIEWPORT: Final = {"width": 1366, "height": 768}
MOBILE_DEVICE: Final = "Pixel 7"
MAX_REQUESTS: Final = 200
MAX_URL_IN_DETAILS: Final = 500
SCROLL_STEPS: Final = 50

# Caminhos e hosts típicos de tela de login: a captura de uma página fechada não é a prova
_LOGIN_PATH = re.compile(
    r"/(login|logon|signin|sign-in|sign_in|entrar|acessar|auth|accounts/login|session/new)"
    r"(/|\?|$|\.)",
    re.IGNORECASE,
)
_LOGIN_HOST = re.compile(r"^(login|accounts|auth|signin|sso)\.", re.IGNORECASE)

_SCROLL_JS: Final = """
async ([steps, pause]) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let y = 0;
  for (let i = 0; i < steps; i++) {
    const height = document.documentElement.scrollHeight;
    if (y >= height) break;
    window.scrollTo(0, y);
    y += window.innerHeight;
    await sleep(pause);
  }
  window.scrollTo(0, 0);
}
"""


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


class ScreenshotStrategy:
    type = CaptureType.SCREENSHOT

    def __init__(
        self,
        browsers: BrowserProvider,
        *,
        egress_ip: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        navigation_timeout_s: float = 30,
        idle_timeout_s: float = 30,
        settle_s: float = 2,
        scroll_pause_ms: int = 150,
    ) -> None:
        self._browsers = browsers
        self._egress_ip = egress_ip or local_egress_ip()
        self._clock = clock
        self._navigation_ms = navigation_timeout_s * 1000
        self._idle_ms = idle_timeout_s * 1000
        self._settle_ms = settle_s * 1000
        self._scroll_pause_ms = scroll_pause_ms

    async def capture(self, job: CaptureJob) -> CaptureResult:
        playwright, browser = await self._browsers.browser()
        options: dict[str, Any] = (
            dict(playwright.devices[MOBILE_DEVICE])
            if job.device is CaptureDevice.MOBILE
            else {"viewport": DESKTOP_VIEWPORT}
        )
        # Sem service worker e sem download: só a página, isolada de capturas anteriores
        context = await browser.new_context(
            **options, service_workers="block", accept_downloads=False, locale="pt-BR"
        )
        try:
            page = await context.new_page()
            requests = _RequestLog()
            page.on("request", requests.on_request)
            page.on("response", requests.on_response)

            started_at = self._clock()
            response = await page.goto(job.url, wait_until="load", timeout=self._navigation_ms)
            await self._settle(page)
            status = response.status if response is not None else None
            if asks_for_login(job.url, page.url, status):
                raise CaptureRejectedError("auth_required")

            screenshot = job.workdir / "screenshot.png"
            html = job.workdir / "page.html"
            await page.screenshot(path=str(screenshot), full_page=True, animations="disabled")
            content = await page.content()
            await asyncio.to_thread(html.write_text, content, encoding="utf-8")
            user_agent = str(await page.evaluate("navigator.userAgent"))
            finished_at = self._clock()
            details = await self._details(page, response, status, requests)
        finally:
            await context.close()

        return CaptureResult(
            files=[
                CapturedFile(kind="screenshot", content_type="image/png", path=screenshot),
                CapturedFile(kind="html", content_type="text/html", path=html),
            ],
            user_agent=user_agent,
            egress_ip=self._egress_ip,
            started_at=started_at,
            finished_at=finished_at,
            details=details,
        )

    async def _settle(self, page: Page) -> None:
        # Página que nunca para (anúncios, chat): segue depois do limite
        with contextlib.suppress(PlaywrightTimeoutError):
            await page.wait_for_load_state("networkidle", timeout=self._idle_ms)
        await page.evaluate(_SCROLL_JS, [SCROLL_STEPS, self._scroll_pause_ms])
        await page.wait_for_timeout(self._settle_ms)

    async def _details(
        self, page: Page, response: Response | None, status: int | None, log: "_RequestLog"
    ) -> dict[str, Any]:
        security = await response.security_details() if response is not None else None
        server = await response.server_addr() if response is not None else None
        return {
            "final_url": page.url,
            "http_status": status,
            "page_title": await page.title(),
            "server_ip": server["ipAddress"] if server else None,
            "tls": tls_details(dict(security) if security else None),
            "viewport": page.viewport_size,
            # Relógio do worker, sincronizado por NTP no host
            "clock": "utc-ntp",
            "requests": log.entries,
            "requests_total": log.total,
        }


class _RequestLog:
    """Requisições feitas pela página (até 200), para o manifest"""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.total = 0
        self._index: dict[int, dict[str, Any]] = {}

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
