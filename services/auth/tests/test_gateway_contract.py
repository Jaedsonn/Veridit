"""Contrato gateway × auth: toda rota do gateway com upstream auth existe no OpenAPI do auth"""

from collections.abc import Iterable, Mapping
from typing import Any

from auth_service.config import Settings
from auth_service.main import create_app
from gateway_service.domain import Route
from gateway_service.routes import ROUTES

AUTH_ROUTES = tuple(route for route in ROUTES if route.upstream == "auth")


def _declares(paths: Mapping[str, Any], route: Route, method: str) -> bool:
    """Rota exata: o próprio caminho. Rota prefix: o caminho ou algum abaixo dele"""
    return any(
        method.lower() in operations
        for path, operations in paths.items()
        if path == route.upstream_path
        or (route.prefix and path.startswith(route.upstream_path + "/"))
    )


def missing_operations(paths: Mapping[str, Any], routes: Iterable[Route]) -> list[str]:
    """Operações que o gateway encaminha e o OpenAPI não declara"""
    return sorted(
        f"{method} {route.upstream_path}"
        for route in routes
        for method in route.methods
        if not _declares(paths, route, method)
    )


def test_organizations_is_the_only_auth_prefix() -> None:
    # O prefix repassa qualquer sufixo ao auth: um novo exige decisão consciente
    assert {r.upstream_path for r in AUTH_ROUTES if r.prefix} == {"/organizations"}


def test_prefix_route_is_satisfied_by_operations_below_it() -> None:
    paths = {"/orgs": {"get": {}}, "/orgs/{id}/members": {"patch": {}}, "/orgsx": {"delete": {}}}
    route = Route(
        "/api/orgs",
        "auth",
        "/orgs",
        public=False,
        methods=frozenset({"GET", "PATCH", "DELETE"}),
        prefix=True,
    )

    assert missing_operations(paths, (route,)) == ["DELETE /orgs"]


def test_missing_operations_lists_path_and_method() -> None:
    paths = {"/me": {"get": {}}, "/auth/login": {"post": {}}}
    routes = (
        Route("/api/me", "auth", "/me", public=False, methods=frozenset({"GET", "PATCH"})),
        Route("/api/auth/login", "auth", "/auth/login", public=True),
        Route("/api/auth/x", "auth", "/auth/x", public=True),
    )

    assert missing_operations(paths, routes) == ["PATCH /me", "POST /auth/x"]


def test_routes_under_another_prefix_fail_the_contract() -> None:
    paths = {"/health/live": {}, "/v1/auth/login": {"post": {}}, "/v1/me": {"get": {}}}
    every_operation = sorted(
        f"{method} {route.upstream_path}" for route in AUTH_ROUTES for method in route.methods
    )

    assert missing_operations(paths, AUTH_ROUTES) == every_operation


def test_gateway_routes_exist_in_auth_openapi(settings: Settings) -> None:
    paths = create_app(settings=settings).openapi()["paths"]
    assert missing_operations(paths, AUTH_ROUTES) == []
