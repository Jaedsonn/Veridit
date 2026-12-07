"""VideoStrategy (#31): gravação real em WebM contra um servidor HTTP local"""

import os
import re
import shutil
import subprocess
import threading
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from glob import glob
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from capture_service.domain import CaptureRejectedError
from capture_service.ports import CaptureJob
from capture_service.strategies.browser import BrowserProvider
from capture_service.strategies.video import OVERLAY_ID, OVERLAY_JS, VideoStrategy

PAGE = b"""<!doctype html><html><head><title>Live de exemplo</title>
<style>body{margin:0} section{height:1200px;border-bottom:2px solid #333}</style></head>
<body><section>parte 1</section><section>parte 2</section><section>fim</section></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/live", "/login"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE if self.path == "/live" else b"<title>Entrar</title>")
        else:
            self.send_response(302)
            self.send_header("Location", "/login")
            self.end_headers()


@pytest.fixture(scope="module")
def site() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
async def browsers() -> AsyncIterator[BrowserProvider]:
    provider = BrowserProvider()
    yield provider
    await provider.close()


def _strategy(browsers: BrowserProvider, **kwargs: int) -> VideoStrategy:
    return VideoStrategy(
        browsers,
        egress_ip="203.0.113.20",
        clock=lambda: datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
        idle_timeout_s=3,
        **kwargs,
    )


def _job(url: str, tmp_path: Path, seconds: int = 10) -> CaptureJob:
    return CaptureJob(capture_id=uuid.uuid4(), url=url, workdir=tmp_path, duration_seconds=seconds)


def probe_seconds(path: Path) -> float:
    """ffprobe quando instalado; senão o ffmpeg que o Playwright baixa para gravar vídeo"""
    if ffprobe := shutil.which("ffprobe"):
        out = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
            capture_output=True,
            text=True,
            check=True,
        )
        return float(out.stdout.strip())
    root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or str(Path.home() / ".cache/ms-playwright")
    [ffmpeg] = glob(f"{root}/ffmpeg-*/ffmpeg-linux")
    out = subprocess.run([ffmpeg, "-i", str(path)], capture_output=True, text=True)
    match = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", out.stderr)
    assert match, out.stderr
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


async def test_records_webm_with_the_requested_duration(
    browsers: BrowserProvider, site: str, tmp_path: Path
) -> None:
    result = await _strategy(browsers).capture(_job(f"{site}/live", tmp_path, seconds=10))

    files = {f.kind: f for f in result.files}
    assert set(files) == {"video", "screenshot", "html"}
    video = files["video"].path
    assert video.name == "video.webm"
    assert files["video"].content_type == "video/webm"
    assert video.read_bytes()[:4] == b"\x1a\x45\xdf\xa3"  # EBML: WebM
    assert 9.0 <= probe_seconds(video) <= 13.0
    assert files["screenshot"].path.read_bytes().startswith(b"\x89PNG")
    # O HTML é o do site: a faixa do Veriditi não entra
    html = files["html"].path.read_text(encoding="utf-8")
    assert "Live de exemplo" in html
    assert OVERLAY_ID not in html

    details = result.details
    assert details["duration_seconds"] == 10
    assert details["video_size"] == {"width": 1280, "height": 720}
    assert details["video_bytes"] == video.stat().st_size > 0
    assert details["final_url"] == f"{site}/live"
    assert details["overlay"] == "url-e-relogio-utc"


async def test_overlay_shows_the_url_and_the_utc_clock() -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        context = await browser.new_context()
        await context.add_init_script(OVERLAY_JS)
        page = await context.new_page()
        await page.goto("data:text/html,<title>x</title><p>conteudo</p>")
        await page.wait_for_selector(f"#{OVERLAY_ID}")
        text = await page.text_content(f"#{OVERLAY_ID}")
        style = await page.eval_on_selector(f"#{OVERLAY_ID}", "e => getComputedStyle(e).position")
        await browser.close()

    assert text is not None
    assert text.startswith("Veriditi | data:text/html")
    assert re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3} UTC$", text)
    assert style == "fixed"


async def test_video_above_the_limit_is_rejected(
    browsers: BrowserProvider, site: str, tmp_path: Path
) -> None:
    with pytest.raises(CaptureRejectedError) as exc:
        await _strategy(browsers, max_video_bytes=1).capture(_job(f"{site}/live", tmp_path))
    assert exc.value.error_code == "video_too_large"


async def test_login_wall_is_rejected_before_recording_the_tour(
    browsers: BrowserProvider, site: str, tmp_path: Path
) -> None:
    with pytest.raises(CaptureRejectedError) as exc:
        await _strategy(browsers).capture(_job(f"{site}/perfil", tmp_path))
    assert exc.value.error_code == "auth_required"
