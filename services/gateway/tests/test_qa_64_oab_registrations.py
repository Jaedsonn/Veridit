"""QA da #64: a rota nova das inscrições não deixa o cliente escolher de quem são"""

import pytest
import respx
from httpx import AsyncClient

from .conftest import EMAIL, TOKEN, USER_ID, TokenFactory


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_forged_user_id_never_reaches_auth_on_oab_registrations(
    client: AsyncClient, auth_mock: respx.MockRouter, make_token: TokenFactory, method: str
) -> None:
    route = auth_mock.route(method=method, path="/me/oab-registrations").respond(200, json=[])
    forged = str(USER_ID + 1)
    headers = {
        "Authorization": f"Bearer {make_token()}",
        "X-User-Id": forged,
        "X-User-Email": "outra@x",
        "X-Internal-Token": "errado",
    }

    await client.request(method, "/api/me/oab-registrations", headers=headers, json={})

    sent = route.calls.last.request.headers
    assert sent.get_list("x-user-id") == [str(USER_ID)]
    assert sent["x-user-email"] == EMAIL
    assert sent["x-internal-token"] == TOKEN


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_oab_registrations_without_token_is_401_and_not_proxied(
    client: AsyncClient, auth_mock: respx.MockRouter, method: str
) -> None:
    route = auth_mock.route(path__startswith="/me/oab-registrations").respond(200, json=[])

    resp = await client.request(
        method, "/api/me/oab-registrations", headers={"X-User-Id": "1"}, json={}
    )

    assert resp.status_code == 401
    assert not route.called


@pytest.mark.parametrize("method", ["GET", "PATCH", "DELETE", "PUT"])
async def test_no_route_addresses_a_registration_by_id(
    client: AsyncClient, auth_mock: respx.MockRouter, make_token: TokenFactory, method: str
) -> None:
    """Revisão e transferência são só da CLI: nada de /api/me/oab-registrations/{id}"""
    route = auth_mock.route(path__startswith="/me/oab-registrations").respond(200, json={})

    resp = await client.request(
        method,
        "/api/me/oab-registrations/1",
        headers={"Authorization": f"Bearer {make_token()}"},
        json={},
    )

    assert resp.status_code in {404, 405}
    assert not route.called
