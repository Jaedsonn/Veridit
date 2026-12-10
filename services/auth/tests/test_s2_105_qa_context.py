"""QA #105: a troca de contexto pelo gateway real, o 401 de sessão encerrada e o reuso depois
de uma troca"""

import pytest
from httpx import AsyncClient

from auth_service.adapters.token_issuer import PyJwtTokenIssuer
from auth_service.models import RevokeReason
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database

from .conftest import gateway_headers
from .test_s2_105_context import (
    PASSWORD,
    REUSE,
    World,
    _events,
    _login,
    _tokens,
    fake_clock,
    world,
)
from .test_s2_106_qa_gateway_to_auth import auth_app, edge

__all__ = ["auth_app", "edge", "fake_clock", "world"]


async def test_gateway_ignores_a_session_id_sent_by_the_client(
    edge: AsyncClient,
    client: AsyncClient,
    db: Database,
    world: World,
    token_issuer: PyJwtTokenIssuer,
) -> None:
    ana = await _login(client, token_issuer, world.ana)
    bruno = await _login(client, token_issuer, world.bruno)
    spoofed = {
        "Authorization": f"Bearer {bruno.access}",
        "X-Session-Id": ana.claims["sid"],
        "X-User-Id": str(world.ana.id),
        "X-Tenant-Id": str(world.org),
        "X-Tenant-Role": "admin",
    }

    res = await edge.post(
        "/api/auth/context",
        headers=spoofed,
        json={"organization_id": world.org, "refresh_token": bruno.refresh},
    )

    assert res.status_code == 200, res.text
    claims = token_issuer.decode_access_token(res.json()["access_token"])
    assert (claims["sub"], claims["sid"], claims["trole"]) == (
        str(world.bruno.id),
        bruno.claims["sid"],
        "member",
    )
    assert await _tokens(db, world.ana.id) == [(world.ana.id, None)]
    assert await _tokens(db, world.bruno.id) == [(world.org, None)]


async def test_gateway_does_not_take_the_refresh_token_as_credential(
    edge: AsyncClient, client: AsyncClient, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    bruno = await _login(client, token_issuer, world.bruno)

    res = await edge.post(
        "/api/auth/context",
        headers={"Authorization": f"Bearer {bruno.refresh}"},
        json={"organization_id": world.org, "refresh_token": bruno.refresh},
    )

    assert res.status_code == 401


async def test_every_ended_session_answers_the_same_401(
    client: AsyncClient, db: Database, world: World, token_issuer: PyJwtTokenIssuer
) -> None:
    logged_out = await _login(client, token_issuer, world.bruno)
    await client.post("/auth/logout", json={"refresh_token": logged_out.refresh})

    by_password = await _login(client, token_issuer, world.bruno)
    other = await _login(client, token_issuer, world.bruno)
    changed = await client.post(
        "/me/password",
        headers=other.headers(),
        json={"current_password": PASSWORD, "new_password": "OutraSenhaForte456"},
    )
    assert changed.is_success, changed.text

    # A sessão que sobrou entra na organização e a pessoa é removida
    assert (await other.switch(client, world.org)).status_code == 200
    removed = await client.delete(
        f"{world.url}/{world.bruno.id}", headers=gateway_headers(world.ana.id)
    )
    assert removed.status_code == 204, removed.text

    responses = [
        await session.switch(client, world.bruno.id) for session in (logged_out, by_password, other)
    ]

    assert [r.status_code for r in responses] == [401, 401, 401]
    assert len({r.content for r in responses}) == 1
    assert [reason for _, reason in await _tokens(db, world.bruno.id)] == [
        RevokeReason.LOGOUT,
        RevokeReason.LOGOUT,
        RevokeReason.MEMBERSHIP_REMOVED,
    ]


@pytest.mark.parametrize("rotated", ["antes_da_troca", "depois_da_troca"])
async def test_reuse_is_still_detected_around_a_switch(
    client: AsyncClient,
    db: Database,
    world: World,
    token_issuer: PyJwtTokenIssuer,
    audit: InMemoryAuditLogger,
    rotated: str,
) -> None:
    bruno = await _login(client, token_issuer, world.bruno)
    if rotated == "antes_da_troca":
        stolen = bruno.refresh
        assert (await bruno.renew(client)).status_code == 200
        assert (await bruno.switch(client, world.org)).status_code == 200
    else:
        assert (await bruno.switch(client, world.org)).status_code == 200
        stolen = bruno.refresh
        assert (await bruno.renew(client)).status_code == 200

    replay = await client.post("/auth/refresh", json={"refresh_token": stolen})

    assert replay.status_code == 401
    assert len(_events(audit, REUSE)) == 1
    assert all(reason is not None for _, reason in await _tokens(db, world.bruno.id))
    assert (await bruno.switch(client, world.org)).status_code == 401
