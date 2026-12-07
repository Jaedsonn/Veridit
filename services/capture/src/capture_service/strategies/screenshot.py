"""Captura de tela com Chromium headless (RF13, #30)

Um navegador por worker e um contexto novo por captura (cookies e cache isolados). A página
é aberta como alguém a veria: banners de cookies não são clicados. Antes do print, espera a
rede ficar ociosa (até 30 s), rola a página para carregar o *lazy loading* e aguarda 2 s.
Sai um PNG da página inteira, o HTML do DOM e os metadados que vão para o manifest.
"""

import asyncio
import contextlib
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Final

from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from capture_service.domain import CaptureRejectedError, CaptureType
from capture_service.ports import CapturedFile, CaptureJob, CaptureResult
from capture_service.strategies.browser import (
    DESKTOP_VIEWPORT,
    BrowserProvider,
    RequestLog,
    asks_for_login,
    context_options,
    local_egress_ip,
    page_details,
)

SCROLL_STEPS: Final = 50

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
        context = await browser.new_context(
            **context_options(playwright, job.device, DESKTOP_VIEWPORT)
        )
        try:
            page = await context.new_page()
            requests = RequestLog()
            requests.attach(page)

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
            details = await page_details(page, response, requests)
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
