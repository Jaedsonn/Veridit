import pytest

from veriditi_common.tenancy import (
    MAX_TENANT_ID,
    ORG_TENANT_ID_FLOOR,
    ROLE_PERMISSIONS,
    InvalidTenantContext,
    Permission,
    Role,
    TenantContext,
    TenantScope,
    build_tenant_context,
    has_permission,
    permissions_of,
    personal_context,
)

ORG = ORG_TENANT_ID_FLOOR + 7
EXPECTED = {
    "admin": {
        "members:manage",
        "credits:purchase",
        "credits:view",
        "evidence:create",
        "evidence:view",
    },
    "member": {"credits:view", "evidence:create", "evidence:view"},
}


def test_matrix_is_exactly_the_expected_table() -> None:
    actual = {role.value: {p.value for p in perms} for role, perms in ROLE_PERMISSIONS.items()}

    assert actual == EXPECTED
    assert set(ROLE_PERMISSIONS) == set(Role)


def test_matrix_is_immutable() -> None:
    with pytest.raises(TypeError):
        ROLE_PERMISSIONS[Role.MEMBER] = frozenset(Permission)  # type: ignore[index]


def test_roles_are_only_admin_and_member() -> None:
    assert {r.value for r in Role} == {"admin", "member"}
    with pytest.raises(ValueError):
        Role("guest")


@pytest.mark.parametrize(("role", "perm"), [(r, p) for r in Role for p in Permission])
def test_has_permission_follows_matrix(role: Role, perm: Permission) -> None:
    assert has_permission(role, perm) is (perm.value in EXPECTED[role.value])
    assert (perm in permissions_of(role)) is has_permission(role, perm)


@pytest.mark.parametrize(
    ("tenant_id", "role", "scope"),
    [
        (42, "admin", TenantScope.PERSONAL),
        (ORG, "admin", TenantScope.ORGANIZATION),
        (ORG, "member", TenantScope.ORGANIZATION),
        (ORG_TENANT_ID_FLOOR, "member", TenantScope.ORGANIZATION),
        (MAX_TENANT_ID, "admin", TenantScope.ORGANIZATION),
    ],
)
def test_build_valid(tenant_id: int, role: str, scope: TenantScope) -> None:
    ctx = build_tenant_context(42, tenant_id, role)

    assert ctx == TenantContext(tenant_id, Role(role))
    assert ctx.scope is scope


@pytest.mark.parametrize(
    ("user_id", "tenant_id", "role", "reason"),
    [
        (42, 43, "admin", "personal_tenant_of_other_user"),
        (42, 42, "member", "personal_tenant_requires_admin"),
        (42, 0, "admin", "tenant_id_out_of_range"),
        (42, -1, "admin", "tenant_id_out_of_range"),
        (42, MAX_TENANT_ID + 1, "admin", "tenant_id_out_of_range"),
        (42, ORG, "guest", "unknown_role"),
        (42, ORG, "", "unknown_role"),
        (42, ORG, "Admin", "unknown_role"),
        (ORG_TENANT_ID_FLOOR, ORG_TENANT_ID_FLOOR, "admin", "user_id_out_of_range"),
        (0, ORG, "admin", "user_id_out_of_range"),
    ],
)
def test_build_invalid(user_id: int, tenant_id: int, role: str, reason: str) -> None:
    with pytest.raises(InvalidTenantContext, match=f"^{reason}$"):
        build_tenant_context(user_id, tenant_id, role)


def test_personal_context() -> None:
    ctx = personal_context(42)

    assert ctx == TenantContext(42, Role.ADMIN)
    assert ctx.is_personal
    assert ctx.can(Permission.MEMBERS_MANAGE)


def test_org_member_context() -> None:
    ctx = TenantContext(ORG, Role.MEMBER)

    assert not ctx.is_personal
    assert ctx.can(Permission.EVIDENCE_CREATE)
    assert not ctx.can(Permission.CREDITS_PURCHASE)
