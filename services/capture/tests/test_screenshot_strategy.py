"""ScreenshotStrategy (#30) com Chromium de verdade contra um servidor HTTP local de fixtures"""

import threading
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from capture_service.domain import CaptureDevice, CaptureRejectedError
from capture_service.ports import CaptureJob
from capture_service.strategies.browser import (
    BrowserProvider,
    asks_for_login,
    local_egress_ip,
    tls_details,
)
from capture_service.strategies.screenshot import ScreenshotStrategy

LONG_PAGE = b"""<!doctype html><html><head><title>Noticia de exemplo</title>
<style>body{margin:0} .bloco{height:900px;border-bottom:1px solid #ccc}</style></head>
<body><div class="bloco">topo</div><div class="bloco">meio</div>
<div id="cookies">Aceitar cookies?</div>
<img id="lazy" loading="lazy" src="/pixel.png" width="10" height="10">
<script>
  // Conteudo que so aparece depois de rolar ate o fim (lazy loading)
  addEventListener('scroll', () => {
    if (scrollY > 1000 && !document.getElementById('tarde')) {
      const p = document.createElement('p'); p.id = 'tarde'; p.textContent = 'carregado ao rolar';
      document.body.appendChild(p);
    }
  });
</script></body></html>"""
PIXEL = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass

    def _send(self, status: int, body: bytes, ctype: str = "text/html", **headers: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/noticia":
            self._send(200, LONG_PAGE)
        elif self.path == "/pixel.png":
            self._send(200, PIXEL, "image/png")
        elif self.path == "/antigo":
            self._send(301, b"", Location="/noticia")
        elif self.path == "/perfil":
            self._send(302, b"", Location="/accounts/login?next=/perfil")
        elif self.path.startswith("/accounts/login"):
            self._send(200, b"<title>Entrar</title><form>senha</form>")
        elif self.path == "/fechado":
            self._send(401, b"<title>Nao autorizado</title>")
        else:
            self._send(404, b"<title>Nao encontrado</title><p>404</p>")


@pytest.fixture(scope="module")
def site() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


@pytest.fixture
async def strategy() -> AsyncIterator[ScreenshotStrategy]:
    browsers = BrowserProvider()
    yield ScreenshotStrategy(
        browsers,
        egress_ip="203.0.113.20",
        clock=lambda: datetime(2026, 12, 8, 12, 0, tzinfo=UTC),
        idle_timeout_s=5,
        settle_s=0.2,
        scroll_pause_ms=50,
    )
    await browsers.close()


def _job(url: str, tmp_path: Path, device: CaptureDevice = CaptureDevice.DESKTOP) -> CaptureJob:
    return CaptureJob(capture_id=uuid.uuid4(), url=url, workdir=tmp_path, device=device)


async def test_full_page_png_html_and_details(
    strategy: ScreenshotStrategy, site: str, tmp_path: Path
) -> None:
    result = await strategy.capture(_job(f"{site}/antigo", tmp_path))

    kinds = {f.kind: f for f in result.files}
    assert set(kinds) == {"screenshot", "html"}
    png = kinds["screenshot"].path.read_bytes()
    assert png.startswith(b"\x89PNG")
    # Página inteira: bem mais alta que a janela de 768 px
    height = int.from_bytes(png[20:24], "big")
    assert height > 1800
    html = kinds["html"].path.read_text(encoding="utf-8")
    assert "Noticia de exemplo" in html
    # Rolou até o fim antes do print (lazy loading)
    assert 'id="tarde"' in html
    # O banner de cookies não foi clicado: continua na página
    assert "Aceitar cookies?" in html

    details = result.details
    assert details["final_url"] == f"{site}/noticia"
    assert details["http_status"] == 200
    assert details["page_title"] == "Noticia de exemplo"
    assert details["server_ip"] == "127.0.0.1"
    assert details["tls"] is None
    assert details["viewport"] == {"width": 1366, "height": 768}
    urls = [r["url"] for r in details["requests"]]
    assert f"{site}/antigo" in urls
    assert f"{site}/pixel.png" in urls
    assert details["requests_total"] >= 3
    assert result.user_agent.startswith("Mozilla/5.0")
    assert result.egress_ip == "203.0.113.20"


async def test_mobile_device_uses_the_phone_viewport(
    strategy: ScreenshotStrategy, site: str, tmp_path: Path
) -> None:
    result = await strategy.capture(_job(f"{site}/noticia", tmp_path, CaptureDevice.MOBILE))

    assert result.details["viewport"]["width"] < 500
    assert "Mobile" in result.user_agent


async def test_error_pages_are_captured_as_they_are(
    strategy: ScreenshotStrategy, site: str, tmp_path: Path
) -> None:
    result = await strategy.capture(_job(f"{site}/sumiu", tmp_path))
    assert result.details["http_status"] == 404


@pytest.mark.parametrize("path", ["/perfil", "/fechado"])
async def test_login_walls_are_rejected_as_auth_required(
    strategy: ScreenshotStrategy, site: str, tmp_path: Path, path: str
) -> None:
    with pytest.raises(CaptureRejectedError) as exc:
        await strategy.capture(_job(f"{site}{path}", tmp_path))
    assert exc.value.error_code == "auth_required"


async def test_unreachable_site_raises_for_retry(
    strategy: ScreenshotStrategy, tmp_path: Path
) -> None:
    with pytest.raises(Exception, match="net::ERR_"):
        await strategy.capture(_job("http://127.0.0.1:9/", tmp_path))


@pytest.mark.parametrize(
    ("requested", "final", "status", "expected"),
    [
        ("https://x.com/a", "https://x.com/a", 200, False),
        ("https://x.com/a", "https://x.com/login?next=/a", 200, True),
        ("https://x.com/a", "https://accounts.x.com/", 200, True),
        ("https://x.com/a", "https://x.com/entrar", 200, True),
        ("https://x.com/a", "https://x.com/b", 200, False),
        ("https://x.com/a", "https://x.com/a", 401, True),
        ("https://x.com/loginhelp", "https://x.com/loginhelp", 200, False),
    ],
)
def test_login_detection(requested: str, final: str, status: int, expected: bool) -> None:
    assert asks_for_login(requested, final, status) is expected


def test_tls_details_are_normalized() -> None:
    assert tls_details(None) is None
    assert tls_details(
        {
            "protocol": "TLS 1.3",
            "subjectName": "exemplo.com.br",
            "issuer": "R11",
            "validFrom": 1764547200,
            "validTo": 1772323200,
        }
    ) == {
        "protocol": "TLS 1.3",
        "subject": "exemplo.com.br",
        "issuer": "R11",
        "valid_from": "2025-12-01T00:00:00+00:00",
        "valid_to": "2026-03-01T00:00:00+00:00",
    }


def test_local_egress_ip_is_an_address() -> None:
    assert local_egress_ip().count(".") == 3
