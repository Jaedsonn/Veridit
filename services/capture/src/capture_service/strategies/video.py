"""Gravação de vídeo da navegação (RF14, #31)

O Playwright grava o contexto em WebM (1280×720). O roteiro é sempre o mesmo, para a prova
ser reproduzível: abre a URL, espera carregar, rola até o fim em velocidade constante, volta
ao topo e fica parado até completar a duração pedida (10 a 60 s). Uma faixa injetada na
página mostra a URL e o relógio UTC durante toda a gravação. No fim sai também uma imagem
de capa e o HTML, e o vídeo só existe depois de o contexto fechar.
"""

import asyncio
import contextlib
import shutil
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Final

from playwright.async_api import Page, ViewportSize
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from capture_service.domain import CaptureRejectedError, CaptureType
from capture_service.ports import CapturedFile, CaptureJob, CaptureResult
from capture_service.strategies.browser import (
    BrowserProvider,
    RequestLog,
    asks_for_login,
    context_options,
    local_egress_ip,
    page_details,
)

VIDEO_SIZE: Final[ViewportSize] = {"width": 1280, "height": 720}
DEFAULT_SECONDS: Final = 30
OVERLAY_ID: Final = "__veriditi_overlay"
# Tempo da volta ao topo e da pausa final, para a rolagem caber na duração
BACK_TO_TOP_MS: Final = 1000
HOLD_MS: Final = 1500
MIN_SCROLL_MS: Final = 2000

# Faixa fixa no rodapé, refeita a cada documento (init script) e atualizada a cada 100 ms
OVERLAY_JS: Final = f"""
(() => {{
  const draw = () => {{
    if (window.__veriditiOverlayOff) return;
    let bar = document.getElementById("{OVERLAY_ID}");
    if (!bar && document.body) {{
      bar = document.createElement("div");
      bar.id = "{OVERLAY_ID}";
      bar.setAttribute("aria-hidden", "true");
      bar.style.cssText = "position:fixed;left:0;right:0;bottom:0;z-index:2147483647;" +
        "padding:6px 10px;background:rgba(0,0,0,.78);color:#fff;pointer-events:none;" +
        "font:600 13px/1.3 monospace;white-space:nowrap;overflow:hidden;text-overflow:ellipsis";
      document.body.appendChild(bar);
    }}
    if (bar) bar.textContent = "Veriditi | " + location.href + " | " +
      new Date().toISOString().replace("T", " ").slice(0, 23) + " UTC";
  }};
  setInterval(draw, 100);
  document.addEventListener("DOMContentLoaded", draw);
}})();
"""

# Rolagem linear até o fim em `ms`, depois volta ao topo
SCROLL_JS: Final = """
async ([ms, backMs]) => {
  const frame = () => new Promise((r) => requestAnimationFrame(r));
  const target = Math.max(0, document.documentElement.scrollHeight - innerHeight);
  const start = performance.now();
  while (true) {
    const t = Math.min(1, (performance.now() - start) / ms);
    window.scrollTo(0, target * t);
    if (t >= 1) break;
    await frame();
  }
  const back = performance.now();
  while (true) {
    const t = Math.min(1, (performance.now() - back) / backMs);
    window.scrollTo(0, target * (1 - t));
    if (t >= 1) break;
    await frame();
  }
}
"""


class VideoStrategy:
    type = CaptureType.VIDEO

    def __init__(
        self,
        browsers: BrowserProvider,
        *,
        egress_ip: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        max_video_bytes: int = 100 * 1024 * 1024,
        navigation_timeout_s: float = 30,
        idle_timeout_s: float = 10,
    ) -> None:
        self._browsers = browsers
        self._egress_ip = egress_ip or local_egress_ip()
        self._clock = clock
        self._max_video_bytes = max_video_bytes
        self._navigation_ms = navigation_timeout_s * 1000
        self._idle_ms = idle_timeout_s * 1000

    async def capture(self, job: CaptureJob) -> CaptureResult:
        seconds = job.duration_seconds or DEFAULT_SECONDS
        playwright, browser = await self._browsers.browser()
        options = context_options(playwright, job.device, VIDEO_SIZE)
        size: ViewportSize = options.get("viewport") or VIDEO_SIZE
        context = await browser.new_context(
            **options, record_video_dir=str(job.workdir / "gravacao"), record_video_size=size
        )
        await context.add_init_script(OVERLAY_JS)
        page = await context.new_page()
        try:
            requests = RequestLog()
            requests.attach(page)
            recording_started = time.monotonic()
            started_at = self._clock()

            response = await page.goto(job.url, wait_until="load", timeout=self._navigation_ms)
            with contextlib.suppress(PlaywrightTimeoutError):
                await page.wait_for_load_state("networkidle", timeout=self._idle_ms)
            status = response.status if response is not None else None
            if asks_for_login(job.url, page.url, status):
                raise CaptureRejectedError("auth_required")

            await self._tour(page, seconds, recording_started)

            cover = job.workdir / "screenshot.png"
            html = job.workdir / "page.html"
            await page.screenshot(path=str(cover), animations="disabled")
            content = await self._html_without_overlay(page)
            await asyncio.to_thread(html.write_text, content, encoding="utf-8")
            user_agent = str(await page.evaluate("navigator.userAgent"))
            details = await page_details(page, response, requests)
        finally:
            # O WebM só é finalizado quando o contexto fecha
            await context.close()
        finished_at = self._clock()

        video = job.workdir / "video.webm"
        recorded = await page.video.path() if page.video else None
        if recorded is None:
            raise RuntimeError("o Playwright não gerou o vídeo")
        await asyncio.to_thread(shutil.move, recorded, video)
        video_bytes = (await asyncio.to_thread(video.stat)).st_size
        if video_bytes > self._max_video_bytes:
            raise CaptureRejectedError("video_too_large")

        details |= {
            "duration_seconds": seconds,
            "recorded_seconds": round(time.monotonic() - recording_started, 1),
            "video_bytes": video_bytes,
            "video_size": size,
            "overlay": "url-e-relogio-utc",
            "cover": "viewport-no-fim-da-gravacao",
        }
        return CaptureResult(
            files=[
                CapturedFile(kind="video", content_type="video/webm", path=video),
                CapturedFile(kind="screenshot", content_type="image/png", path=cover),
                CapturedFile(kind="html", content_type="text/html", path=html),
            ],
            user_agent=user_agent,
            egress_ip=self._egress_ip,
            started_at=started_at,
            finished_at=finished_at,
            details=details,
        )

    async def _tour(self, page: Page, seconds: int, recording_started: float) -> None:
        """Rola em velocidade constante no tempo que sobrar da duração e completa a espera"""
        total_ms = seconds * 1000
        elapsed_ms = (time.monotonic() - recording_started) * 1000
        scroll_ms = max(MIN_SCROLL_MS, total_ms - elapsed_ms - BACK_TO_TOP_MS - HOLD_MS)
        await page.evaluate(SCROLL_JS, [scroll_ms, BACK_TO_TOP_MS])
        remaining_ms = total_ms - (time.monotonic() - recording_started) * 1000
        if remaining_ms > 0:
            await page.wait_for_timeout(remaining_ms)

    async def _html_without_overlay(self, page: Page) -> str:
        """O HTML da prova é o do site: a faixa do Veriditi sai antes de serializar"""
        await page.evaluate(
            f"() => {{ window.__veriditiOverlayOff = true;"
            f" document.getElementById('{OVERLAY_ID}')?.remove(); }}"
        )
        return await page.content()
