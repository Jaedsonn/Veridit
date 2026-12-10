import pytest
from starlette.exceptions import HTTPException

from gateway_service.domain import RateLimit, Route, Upstream
from gateway_service.routes import (
    CAPTURE_LIMIT,
    CONTEXT_LIMIT,
    FORGOT_EMAIL_LIMIT,
    FORGOT_IP_LIMIT,
    LOGIN_LIMIT,
    MFA_EMAIL_LIMIT,
    MFA_LIMIT,
    ORDER_LIMIT,
    ORGANIZATION_LIMIT,
    REGISTER_LIMIT,
    RESEND_LIMIT,
    RESET_LIMIT,
    ROUTES,
    VERIFY_LIMIT,
)
from gateway_service.routing import ALLOWED_METHODS, RouteTable, is_safe_path

UPSTREAMS = {
    "auth": Upstream("auth", "http://auth.test", "autenticação"),
    "payment": Upstream("payment", "http://payment.test", "pagamento"),
    "monitoring": Upstream("monitoring", "http://monitoring.test", "auditoria"),
    "storage": Upstream("storage", "http://storage.test", "armazenamento"),
    "capture": Upstream("capture", "http://capture.test", "captura"),
}


@pytest.fixture
def table() -> RouteTable:
    return RouteTable(ROUTES, UPSTREAMS)


def _status(table: RouteTable, method: str, path: str) -> int:
    with pytest.raises(HTTPException) as exc:
        table.match(method, path)
    return exc.value.status_code


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: r.path)
def test_each_route_matches_only_its_methods(table: RouteTable, route: Route) -> None:
    for method in route.methods:
        match = table.match(method, route.path)
        assert match.route is route
        assert match.upstream_path == route.upstream_path
    # Um path pode ter duas entradas (organizações): 405 é o que nenhuma delas declara
    declared = {m for r in ROUTES if r.path == route.path for m in r.methods}
    for method in ALLOWED_METHODS - declared:
        assert _status(table, method, route.path) == 405


def test_upstream_path_drops_api_prefix(table: RouteTable) -> None:
    for route in ROUTES:
        assert route.upstream_path == route.path.removeprefix("/api")


def test_method_not_allowed_lists_allowed_methods(table: RouteTable) -> None:
    with pytest.raises(HTTPException) as exc:
        table.match("DELETE", "/api/me")

    assert exc.value.status_code == 405
    assert exc.value.headers == {"Allow": "GET, PATCH"}


@pytest.mark.parametrize("method", ["HEAD", "OPTIONS"])
def test_head_and_options_are_not_allowed(table: RouteTable, method: str) -> None:
    assert _status(table, method, "/api/me") == 405


@pytest.mark.parametrize(
    "path",
    [
        "/api/notifications",
        "/api/events",
        "/api/internal/events",
        "/api/monitoring/events",
        "/api/auth",
        "/api/auth/login/x",
        "/api/me/",
        "/api/me/password/x",
    ],
)
def test_unknown_paths_are_404(table: RouteTable, path: str) -> None:
    assert _status(table, "POST", path) == 404


def test_rate_limits_by_route(table: RouteTable) -> None:
    def limit(path: str) -> object:
        return table.match("POST", path).route.rate_limits

    assert limit("/api/auth/login") == (LOGIN_LIMIT,)
    assert limit("/api/auth/register") == (REGISTER_LIMIT,)
    assert limit("/api/auth/verify-email/resend") == (RESEND_LIMIT,)
    assert limit("/api/auth/verify-email") == ()
    assert limit("/api/auth/refresh") == ()
    assert limit("/api/auth/password/forgot") == (FORGOT_IP_LIMIT, FORGOT_EMAIL_LIMIT)
    assert limit("/api/auth/password/reset") == (RESET_LIMIT,)
    assert limit("/api/orders") == (ORDER_LIMIT,)
    assert limit("/api/auth/mfa/verify") == (MFA_LIMIT,)
    assert limit("/api/auth/mfa/email/send") == (MFA_EMAIL_LIMIT,)
    assert limit("/api/me/mfa/totp/confirm") == (MFA_LIMIT,)
    assert limit("/api/verify") == (VERIFY_LIMIT,)
    assert limit("/api/captures/0c3b9b6e-6c43-4a49-9d3f-1d0f1b2e3c4d") == (CAPTURE_LIMIT,)
    assert limit("/api/orders/0c3b9b6e-6c43-4a49-9d3f-1d0f1b2e3c4d/simulate-payment") == (
        ORDER_LIMIT,
    )


def test_public_and_protected_routes() -> None:
    protected = {r.path for r in ROUTES if not r.public}

    assert protected == {
        "/api/auth/logout",
        "/api/auth/context",
        "/api/me",
        "/api/me/password",
        "/api/me/oab-registrations",
        "/api/me/mfa/totp/setup",
        "/api/me/mfa/totp/confirm",
        "/api/orders",
        "/api/credits",
        "/api/audit/me",
        "/api/audit/tenant",
        "/api/evidences",
        "/api/captures",
        "/api/captures/interactive",
        "/api/organizations",
    }


def test_table_does_not_reach_internal_services() -> None:
    assert {r.upstream for r in ROUTES} == {"auth", "payment", "monitoring", "storage", "capture"}
    for route in ROUTES:
        assert "notification" not in route.path
        assert "monitoring" not in route.path
        assert "internal" not in route.upstream_path
    # Do monitoring, só o histórico do usuário e a trilha do tenant, ambos com sessão
    assert [(r.path, r.public) for r in ROUTES if r.upstream == "monitoring"] == [
        ("/api/audit/me", False),
        ("/api/audit/tenant", False),
    ]


@pytest.mark.parametrize("path", [b"/api/me", b"/api/auth/verify-email/resend", b"/api/x.y_z~1"])
def test_safe_paths(path: bytes) -> None:
    assert is_safe_path(path)


@pytest.mark.parametrize(
    "path",
    [
        b"/api/me/../auth/login",
        b"/api/./me",
        b"/api/..",
        b"/api//me",
        b"/api/%2e%2e/me",
        b"/api/me%2Fpassword",
        b"/api/me%00",
        b"/api/me\\x",
        b"/api",
        b"/api/",
        b"/api/me/",
        b"/apix/me",
        b"/internal/events",
        b"/api/m\xc3\xa9",
        b"/api/me\x80",
        b"/api/me x",
    ],
)
def test_unsafe_paths(path: bytes) -> None:
    assert not is_safe_path(path)


def test_rejects_duplicate_path_and_method() -> None:
    routes = (
        Route("/api/me", "auth", "/me", public=False, methods=frozenset({"GET"})),
        Route("/api/me", "auth", "/me2", public=False, methods=frozenset({"GET", "PATCH"})),
    )
    with pytest.raises(ValueError, match="duplicada"):
        RouteTable(routes, UPSTREAMS)


def test_same_path_with_other_methods_is_fine() -> None:
    routes = (
        Route("/api/me", "auth", "/me", public=False, methods=frozenset({"GET"})),
        Route("/api/me", "auth", "/me", public=False, methods=frozenset({"PATCH"})),
    )
    table = RouteTable(routes, UPSTREAMS)

    assert table.match("PATCH", "/api/me").route is routes[1]


@pytest.mark.parametrize(
    ("route", "message"),
    [
        (Route("/api/x", "notification", "/x", public=True), "desconhecido"),
        (Route("/api/../x", "auth", "/x", public=True), "inseguro"),
        (Route("/internal/x", "auth", "/x", public=True), "inseguro"),
        (Route("/api/x", "auth", "/a/../internal", public=True), "inseguro"),
        (Route("/api/x", "auth", "x", public=True), "inseguro"),
        (Route("/api/x", "auth", "/x", public=True, methods=frozenset({"TRACE"})), "Método"),
        (Route("/api/x", "auth", "/x", public=True, methods=frozenset()), "Método"),
    ],
)
def test_rejects_invalid_routes(route: Route, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        RouteTable((route,), UPSTREAMS)


@pytest.mark.parametrize(
    "limits",
    [
        (RateLimit("x", 0, 60.0),),
        (RateLimit("ok", 1, 60.0), RateLimit("x", 1, 0.0)),
        (RateLimit("x", 1, 60.0), RateLimit("x", 2, 60.0)),
    ],
    ids=["zero-capacity", "second-limit-zero-period", "repeated-name"],
)
def test_rejects_invalid_rate_limits(limits: tuple[RateLimit, ...]) -> None:
    route = Route("/api/x", "auth", "/x", public=True, rate_limits=limits)
    with pytest.raises(ValueError, match="Rate limit"):
        RouteTable((route,), UPSTREAMS)


def test_prefix_route_matches_segment_boundary() -> None:
    table = RouteTable(ROUTES, UPSTREAMS)

    assert table.match("GET", "/api/captures").upstream_path == "/captures"
    assert table.match("GET", "/api/captures/12").upstream_path == "/captures/12"
    assert table.match("GET", "/api/captures/12/files").upstream_path == "/captures/12/files"
    assert _status(table, "GET", "/api/capturesx") == 404
    assert _status(table, "DELETE", "/api/captures/12") == 405


def test_longest_prefix_wins() -> None:
    short = Route("/api/a", "auth", "/a", public=True, methods=frozenset({"GET"}), prefix=True)
    long = Route("/api/a/b", "auth", "/ab", public=True, methods=frozenset({"GET"}), prefix=True)
    table = RouteTable((short, long), UPSTREAMS)

    assert table.match("GET", "/api/a/b/c").upstream_path == "/ab/c"
    assert table.match("GET", "/api/a/x").upstream_path == "/a/x"


def test_upstream_lookup(table: RouteTable) -> None:
    assert table.upstream("auth") == UPSTREAMS["auth"]


@pytest.mark.parametrize(
    ("method", "path", "upstream_path"),
    [
        ("GET", "/api/packages", "/packages"),
        ("POST", "/api/orders", "/orders"),
        ("GET", "/api/orders/abc", "/orders/abc"),
        ("POST", "/api/orders/abc/simulate-payment", "/orders/abc/simulate-payment"),
        ("GET", "/api/credits/balance", "/credits/balance"),
        ("GET", "/api/credits/statement", "/credits/statement"),
    ],
)
def test_payment_paths_reach_payment(
    table: RouteTable, method: str, path: str, upstream_path: str
) -> None:
    match = table.match(method, path)
    assert match.route.upstream == "payment"
    assert match.upstream_path == upstream_path


def test_payment_rejects_other_methods(table: RouteTable) -> None:
    assert _status(table, "POST", "/api/packages") == 405
    assert _status(table, "DELETE", "/api/orders/abc") == 405
    assert _status(table, "POST", "/api/credits/balance") == 405


@pytest.mark.parametrize(
    ("method", "path", "limits"),
    [
        ("GET", "/api/organizations", ()),
        ("GET", "/api/organizations/1/members", ()),
        ("POST", "/api/organizations", (ORGANIZATION_LIMIT,)),
        ("POST", "/api/organizations/1/members", (ORGANIZATION_LIMIT,)),
        ("POST", "/api/organizations/1/leave", (ORGANIZATION_LIMIT,)),
        ("PATCH", "/api/organizations/1/members/2", (ORGANIZATION_LIMIT,)),
        ("DELETE", "/api/organizations/1/members/2", (ORGANIZATION_LIMIT,)),
    ],
)
def test_organization_routes_reach_auth(
    table: RouteTable, method: str, path: str, limits: tuple[RateLimit, ...]
) -> None:
    match = table.match(method, path)

    assert (match.route.upstream, match.route.public) == ("auth", False)
    assert match.upstream_path == path.removeprefix("/api")
    assert match.route.rate_limits == limits


def test_context_switch_reaches_auth_with_session_and_limit(table: RouteTable) -> None:
    match = table.match("POST", "/api/auth/context")

    assert (match.route.upstream, match.route.public) == ("auth", False)
    assert match.upstream_path == "/auth/context"
    assert match.route.rate_limits == (CONTEXT_LIMIT,)
    assert _status(table, "GET", "/api/auth/context") == 405


@pytest.mark.parametrize("path", ["/api/organizations", "/api/organizations/1/members/2"])
def test_organizations_do_not_accept_put(table: RouteTable, path: str) -> None:
    with pytest.raises(HTTPException) as exc:
        table.match("PUT", path)

    assert exc.value.status_code == 405
    assert exc.value.headers == {"Allow": "DELETE, GET, PATCH, POST"}


def test_organizations_prefix_stops_at_the_segment(table: RouteTable) -> None:
    assert _status(table, "GET", "/api/organizationsx") == 404
