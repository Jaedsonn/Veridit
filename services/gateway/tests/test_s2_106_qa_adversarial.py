"""QA #106: forja de headers de tenant, claims tortas, prefixo e rate limit"""

import base64
import json
import time
from collections.abc import Iterator

import pytest
import respx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from starlette.datastructures import Headers

from gateway_service.adapters.jwt_verifier import RS256JwtVerifier
from gateway_service.adapters.reverse_proxy import upstream_headers
from gateway_service.domain import InvalidTokenError, Principal, Route
from gateway_service.routes import ORGANIZATION_LIMIT, ROUTES
from veriditi_common.tenancy import (
    ORG_TENANT_ID_FLOOR,
    Role,
    TenantContext,
    personal_context,
)

from .conftest import (
    AUDIENCE,
    AUTH,
    CAPTURE,
    EMAIL,
    ISSUER,
    MONITORING,
    PAYMENT,
    STORAGE,
    TOKEN,
    USER_ID,
    RsaKeys,
    TokenFactory,
    raw_request,
)

ORG = ORG_TENANT_ID_FLOOR + 7
TENANT_HEADERS = (b"x-tenant-id", b"x-tenant-role")
FORGED = [
    ("X-Tenant-Id", str(ORG)),
    ("x-tenant-id", "1"),
    ("X-TENANT-ID", "2"),
    ("X-Tenant-Role", "admin"),
    ("x-TeNaNt-RoLe", "admin"),
    ("X_Tenant_Id", str(ORG)),
    ("x_tenant_role", "admin"),
    ("X-Tenant_Id", str(ORG)),
    ("Connection", "X-Tenant-Id, X-Tenant-Role, X-Internal-Token"),
]


@pytest.fixture
def upstreams() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as mock:
        for base in (AUTH, PAYMENT, MONITORING, STORAGE, CAPTURE):
            mock.route(url__startswith=base).respond(200, json={})
        yield mock


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: f"{r.path}:{','.join(sorted(r.methods))}")
async def test_no_route_lets_a_client_tenant_header_through(
    client: AsyncClient, upstreams: respx.MockRouter, make_token: TokenFactory, route: Route
) -> None:
    headers = list(FORGED)
    if not route.public:
        headers.append(("Authorization", f"Bearer {make_token(tid=ORG, trole='member')}"))
    method = sorted(route.methods)[0]
    path = f"{route.path}/1" if route.prefix else route.path

    resp = await client.request(method, path, headers=headers, json={})

    assert resp.status_code == 200, resp.text
    sent = upstreams.calls.last.request.headers
    tenant = [(k, v) for k, v in sent.multi_items() if "tenant" in k.lower()]
    expected = [] if route.public else [("x-tenant-id", str(ORG)), ("x-tenant-role", "member")]
    assert tenant == expected


@pytest.mark.parametrize("with_principal", [True, False])
def test_route_extra_headers_cannot_reopen_the_tenant_headers(with_principal: bool) -> None:
    principal = Principal(USER_ID, EMAIL, tenant=personal_context(USER_ID))
    client_headers = Headers(
        raw=[(b"x-tenant-id", str(ORG).encode()), (b"X-Tenant-Role", b"admin")]
    )

    sent = upstream_headers(
        client_headers,
        principal=principal if with_principal else None,
        client_ip=None,
        request_id="r",
        internal_token=SecretStr(TOKEN),
        extra=frozenset({"X-Tenant-Id", "x-tenant-role", "X-TENANT-ID"}),
    )

    tenant = [(name, value) for name, value in sent if name.lower() in TENANT_HEADERS]
    own = [(b"x-tenant-id", str(USER_ID).encode()), (b"x-tenant-role", b"admin")]
    assert tenant == (own if with_principal else [])


# Claims: o payload é assinado à mão para mandar JSON que o jwt.encode não geraria


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _signed(rsa_keys: RsaKeys, extra: str) -> str:
    now = int(time.time())
    base = json.dumps(
        {
            "sub": str(USER_ID),
            "email": EMAIL,
            "iat": now,
            "exp": now + 900,
            "iss": ISSUER,
            "aud": AUDIENCE,
        }
    )
    payload = f"{base[:-1]},{extra}}}".encode()
    signing = f"{_b64(json.dumps({'alg': 'RS256', 'typ': 'JWT'}).encode())}.{_b64(payload)}"
    signature = rsa_keys.private.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing}.{_b64(signature)}"


@pytest.fixture
def verifier(rsa_keys: RsaKeys) -> RS256JwtVerifier:
    return RS256JwtVerifier(rsa_keys.public, issuer=ISSUER, audience=AUDIENCE)


@pytest.mark.parametrize(
    "extra",
    [
        f'"tid": {USER_ID}.0, "trole": "admin"',
        f'"tid": {ORG}e0, "trole": "member"',
        '"tid": NaN, "trole": "admin"',
        '"tid": Infinity, "trole": "admin"',
        '"tid": false, "trole": "admin"',
        '"tid": true, "trole": "admin"',
        f'"tid": "{USER_ID}", "trole": "admin"',
        f'"tid": {{"id": {ORG}}}, "trole": "admin"',
        f'"tid": {10**100}, "trole": "admin"',
        f'"tid": {"9" * 5000}, "trole": "admin"',
        f'"tid": {ORG_TENANT_ID_FLOOR - 1}, "trole": "admin"',
        f'"tid": {ORG}, "trole": ""',
        f'"tid": {ORG}, "trole": "admin "',
        f'"tid": {ORG}, "trole": "admin\\u0000"',
        f'"tid": {ORG}, "trole": true',
        f'"tid": {ORG}, "trole": {{}}',
    ],
    ids=lambda v: v[:50],
)
def test_malformed_claims_are_invalid_token_never_500(
    verifier: RS256JwtVerifier, rsa_keys: RsaKeys, extra: str
) -> None:
    with pytest.raises(InvalidTokenError):
        verifier.verify(_signed(rsa_keys, extra))


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        (f'"TID": {ORG}, "Trole": "member"', personal_context(USER_ID)),
        (f'"tenant_id": {ORG}, "role": "member"', personal_context(USER_ID)),
        (
            f'"tid": {ORG_TENANT_ID_FLOOR}, "trole": "member"',
            TenantContext(ORG_TENANT_ID_FLOOR, Role.MEMBER),
        ),
    ],
    ids=["caixa", "outros-nomes", "piso-das-organizacoes"],
)
def test_only_the_exact_claim_names_set_the_tenant(
    verifier: RS256JwtVerifier, rsa_keys: RsaKeys, extra: str, expected: TenantContext
) -> None:
    assert verifier.verify(_signed(rsa_keys, extra)).tenant == expected


# Prefixo


@pytest.mark.parametrize(
    "raw_path",
    [
        b"/api/organizations/..",
        b"/api/organizations/./1",
        b"/api/organizations/1/../../internal/audit",
        b"/api/organizations//internal",
        b"/api/organizations/%2E%2E/me",
        b"/api/organizations/%252e%252e/me",
        b"/api/organizations/..%2fme",
        b"/api/organizations/..%5cme",
        b"/api/organizations/..\\me",
        b"/api/organizations/..;/me",
        b"/api/organizations/1%00",
        b"/api/organizations;/me",
        b"/api/organizations%2f1",
        b"/api/%6Frganizations",
        b"/api/organizations/1/members/",
        b"/api/Organizations",
    ],
)
async def test_hostile_paths_are_404_for_writes_and_reads(
    app: FastAPI, upstreams: respx.MockRouter, make_token: TokenFactory, raw_path: bytes
) -> None:
    headers = [(b"authorization", f"Bearer {make_token()}".encode())]

    statuses = [(await raw_request(app, m, raw_path, headers)).status for m in ("GET", "POST")]

    assert statuses == [404, 404]
    assert not upstreams.calls


# Rate limit


async def _exhaust(client: AsyncClient, headers: dict[str, str]) -> None:
    for _ in range(ORGANIZATION_LIMIT.capacity):
        resp = await client.post("/api/organizations", headers=headers, json={})
        assert resp.status_code == 200


@pytest.mark.parametrize(
    ("method", "path", "extra"),
    [
        ("POST", "/api/organizations/999/members", {}),
        ("POST", "/api/organizations/1/members?x=1", {}),
        ("PATCH", "/api/organizations/1/members/2", {}),
        ("DELETE", "/api/organizations/1/members/2", {}),
        ("POST", "/api/organizations", {"X-Forwarded-For": "198.51.100.1"}),
        ("POST", "/api/organizations", {"X-Real-IP": "198.51.100.1"}),
    ],
)
async def test_exhausted_write_limit_is_not_bypassed(
    client: AsyncClient,
    upstreams: respx.MockRouter,
    make_token: TokenFactory,
    method: str,
    path: str,
    extra: dict[str, str],
) -> None:
    await _exhaust(client, {"Authorization": f"Bearer {make_token()}"})
    # Outra conta no mesmo IP: o bucket é por IP
    other = {"Authorization": f"Bearer {make_token(sub='7', email='b@x.com')}", **extra}

    resp = await client.request(method, path, headers=other, json={})

    assert resp.status_code == 429
    assert len(upstreams.calls) == ORGANIZATION_LIMIT.capacity


@pytest.mark.parametrize("method", ["PUT", "HEAD", "OPTIONS", "post"])
async def test_other_methods_never_reach_auth(
    app: FastAPI, upstreams: respx.MockRouter, make_token: TokenFactory, method: str
) -> None:
    headers = [
        (b"authorization", f"Bearer {make_token()}".encode()),
        (b"x-http-method-override", b"POST"),
    ]

    resp = await raw_request(app, method, b"/api/organizations/1/members", headers)

    assert resp.status == 405
    assert not upstreams.calls


async def test_method_override_on_a_read_is_dropped(
    client: AsyncClient, upstreams: respx.MockRouter, make_token: TokenFactory
) -> None:
    headers = {
        "Authorization": f"Bearer {make_token()}",
        "X-HTTP-Method-Override": "DELETE",
    }

    await client.get("/api/organizations/1/members/2?_method=DELETE", headers=headers)

    sent = upstreams.calls.last.request
    assert sent.method == "GET"
    assert "x-http-method-override" not in sent.headers
