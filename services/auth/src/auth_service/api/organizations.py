"""Rotas de organizações e membros (#104, RF23); o gateway as expõe em /api/organizations (#106)

O papel do ator é lido no banco, na organização do caminho, e não do tenant ativo do token: ele
pode ser outro e estar até 900 s atrás.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response, status

from auth_service.dependencies import (
    CurrentUserDep,
    RequestContextDep,
    get_add_member_use_case,
    get_change_member_role_use_case,
    get_create_organization_use_case,
    get_leave_organization_use_case,
    get_list_members_use_case,
    get_list_my_organizations_use_case,
    get_remove_member_use_case,
)
from auth_service.domain.organization import OrganizationEntity
from auth_service.schemas import (
    MemberCreate,
    MemberRead,
    MemberReadAdmin,
    MemberRoleUpdate,
    OrganizationCreate,
    OrganizationRead,
)
from auth_service.use_cases.organizations import (
    AddMember,
    AddMemberCommand,
    ChangeMemberRole,
    ChangeMemberRoleCommand,
    CreateOrganization,
    CreateOrganizationCommand,
    LeaveOrganization,
    ListMembers,
    ListMyOrganizations,
    RemoveMember,
    RemoveMemberCommand,
)
from veriditi_common.tenancy import MAX_TENANT_ID, Role

router = APIRouter(prefix="/organizations", tags=["organizations"])

OrganizationId = Annotated[int, Path(ge=1, le=MAX_TENANT_ID)]
# `{member_user_id}`, não `{user_id}`: o `get_current_user` já tem um `user_id` (o header
# X-User-Id) e o FastAPI o leria como parâmetro do caminho
MemberId = Annotated[int, Path(ge=1, le=MAX_TENANT_ID)]


def _read(organization: OrganizationEntity, role: Role) -> OrganizationRead:
    return OrganizationRead(
        id=organization.id,
        cnpj=organization.cnpj,
        legal_name=organization.legal_name,
        trade_name=organization.trade_name,
        role=role,
        created_at=organization.created_at,
    )


@router.post("", response_model=OrganizationRead, status_code=status.HTTP_201_CREATED)
async def create_organization(
    payload: OrganizationCreate,
    current_user: CurrentUserDep,
    ctx: RequestContextDep,
    use_case: Annotated[CreateOrganization, Depends(get_create_organization_use_case)],
) -> OrganizationRead:
    organization = await use_case.execute(
        CreateOrganizationCommand(
            actor_id=current_user.id,
            cnpj=payload.cnpj,
            legal_name=payload.legal_name,
            trade_name=payload.trade_name,
        ),
        ctx,
    )
    return _read(organization, Role.ADMIN)


@router.get("", response_model=list[OrganizationRead])
async def list_organizations(
    current_user: CurrentUserDep,
    use_case: Annotated[ListMyOrganizations, Depends(get_list_my_organizations_use_case)],
) -> list[OrganizationRead]:
    return [_read(org, role) for org, role in await use_case.execute(current_user.id)]


@router.get("/{organization_id}/members", response_model=list[MemberReadAdmin] | list[MemberRead])
async def list_members(
    organization_id: OrganizationId,
    current_user: CurrentUserDep,
    use_case: Annotated[ListMembers, Depends(get_list_members_use_case)],
) -> list[MemberReadAdmin] | list[MemberRead]:
    result = await use_case.execute(actor_id=current_user.id, organization_id=organization_id)
    if result.show_email:
        return [MemberReadAdmin.model_validate(m) for m in result.members]
    return [MemberRead.model_validate(m) for m in result.members]


@router.post(
    "/{organization_id}/members",
    response_model=MemberReadAdmin,
    status_code=status.HTTP_201_CREATED,
)
async def add_member(
    organization_id: OrganizationId,
    payload: MemberCreate,
    current_user: CurrentUserDep,
    ctx: RequestContextDep,
    use_case: Annotated[AddMember, Depends(get_add_member_use_case)],
) -> MemberReadAdmin:
    member = await use_case.execute(
        AddMemberCommand(
            actor_id=current_user.id,
            organization_id=organization_id,
            email=payload.email,
            role=payload.role,
        ),
        ctx,
    )
    return MemberReadAdmin.model_validate(member)


@router.patch("/{organization_id}/members/{member_user_id}", response_model=MemberReadAdmin)
async def change_member_role(
    organization_id: OrganizationId,
    member_user_id: MemberId,
    payload: MemberRoleUpdate,
    current_user: CurrentUserDep,
    ctx: RequestContextDep,
    use_case: Annotated[ChangeMemberRole, Depends(get_change_member_role_use_case)],
) -> MemberReadAdmin:
    member = await use_case.execute(
        ChangeMemberRoleCommand(
            actor_id=current_user.id,
            organization_id=organization_id,
            user_id=member_user_id,
            role=payload.role,
        ),
        ctx,
    )
    return MemberReadAdmin.model_validate(member)


@router.delete(
    "/{organization_id}/members/{member_user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def remove_member(
    organization_id: OrganizationId,
    member_user_id: MemberId,
    current_user: CurrentUserDep,
    ctx: RequestContextDep,
    use_case: Annotated[RemoveMember, Depends(get_remove_member_use_case)],
) -> Response:
    await use_case.execute(
        RemoveMemberCommand(
            actor_id=current_user.id, organization_id=organization_id, user_id=member_user_id
        ),
        ctx,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{organization_id}/leave",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def leave_organization(
    organization_id: OrganizationId,
    current_user: CurrentUserDep,
    ctx: RequestContextDep,
    use_case: Annotated[LeaveOrganization, Depends(get_leave_organization_use_case)],
) -> Response:
    await use_case.execute(actor_id=current_user.id, organization_id=organization_id, ctx=ctx)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
