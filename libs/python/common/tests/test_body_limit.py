from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from starlette.types import Message

from veriditi_common.errors import install_error_handlers
from veriditi_common.health import build_health_router
from veriditi_common.middleware import (
    REQUEST_ID_HEADER,
    BodySizeLimitMiddleware,
    RequestContextMiddleware,
)

LIMIT = 1024
TOO_LARGE = {
    "detail": {"code": "payload_too_large", "message": "Corpo da requisição grande demais."}
}


def _app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(build_health_router())

    @app.post("/echo")
    async def echo(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.get("/ping")
    async def ping(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.post("/json")
    async def json_body(payload: dict[str, str]) -> dict[str, int]:
        return {"keys": len(payload)}

    app.add_middleware(BodySizeLimitMiddleware, max_bytes=LIMIT)
    app.add_middleware(RequestContextMiddleware)
    return app


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://t") as ac:
        yield ac


async def _chunks(total: int, size: int = 256) -> AsyncIterator[bytes]:
    for start in range(0, total, size):
        yield b"a" * min(size, total - start)


async def test_body_at_the_limit_passes(client: AsyncClient) -> None:
    resp = await client.post("/echo", content=b"a" * LIMIT)

    assert resp.status_code == 200
    assert resp.json() == {"size": LIMIT}


async def test_declared_length_above_limit_is_rejected_before_reading(
    client: AsyncClient,
) -> None:
    resp = await client.post("/echo", content=b"a" * (LIMIT + 1))

    assert resp.status_code == 413
    assert resp.json() == TOO_LARGE
    assert REQUEST_ID_HEADER in resp.headers


@pytest.mark.parametrize("path", ["/echo", "/json"])
async def test_stream_without_length_is_counted(client: AsyncClient, path: str) -> None:
    resp = await client.post(
        path, content=_chunks(LIMIT * 4), headers={"content-type": "application/json"}
    )

    assert "content-length" not in resp.request.headers
    assert resp.status_code == 413
    assert resp.json() == TOO_LARGE


async def test_small_stream_without_length_passes(client: AsyncClient) -> None:
    resp = await client.post("/echo", content=_chunks(LIMIT))

    assert resp.status_code == 200
    assert resp.json() == {"size": LIMIT}


async def test_get_with_small_body_and_health_pass(client: AsyncClient) -> None:
    ping = await client.request("GET", "/ping", content=b"a" * 10)
    health = await client.get("/health/live")

    assert (ping.status_code, ping.json()) == (200, {"size": 10})
    assert (health.status_code, health.json()) == (200, {"status": "ok"})


@pytest.mark.parametrize("declared", ["²", "¹²", "-1", "abc"])
async def test_invalid_content_length_falls_back_to_counting(declared: str) -> None:
    app = _app()
    # Headers ASGI chegam em latin-1: "²" vira o byte 0xb2
    headers = [
        (b"content-length", declared.encode("latin-1")),
        (b"content-type", b"application/json"),
    ]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/echo",
        "raw_path": b"/echo",
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 1),
        "server": ("t", 80),
    }
    messages = [{"type": "http.request", "body": b"a" * (LIMIT + 1), "more_body": False}]
    sent: list[Message] = []

    async def receive() -> Message:
        return messages.pop(0) if messages else {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, send)

    assert sent[0]["status"] == 413


async def test_path_limit_raises_the_ceiling_only_on_that_path() -> None:
    app = FastAPI()

    @app.post("/upload")
    async def upload(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    @app.post("/other")
    async def other(request: Request) -> dict[str, int]:
        return {"size": len(await request.body())}

    app.add_middleware(BodySizeLimitMiddleware, max_bytes=LIMIT, path_limits={"/upload": 4 * LIMIT})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        big = b"a" * (2 * LIMIT)
        assert (await client.post("/upload", content=big)).status_code == 200
        assert (await client.post("/upload", content=_chunks(2 * LIMIT))).status_code == 200
        assert (await client.post("/upload", content=b"a" * (4 * LIMIT + 1))).status_code == 413
        assert (await client.post("/other", content=big)).status_code == 413
