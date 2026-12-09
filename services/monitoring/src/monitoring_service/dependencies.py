from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from monitoring_service.adapters.sqlalchemy_repo import SqlAlchemyAuditEventRepository
from monitoring_service.ports import AuditEventRepository
from monitoring_service.use_cases.ingest_event import IngestAuditEvent
from monitoring_service.use_cases.list_events import ListAuditEvents
from monitoring_service.use_cases.my_activity import ListMyActivity
from monitoring_service.use_cases.tenant_activity import ListTenantActivity
from monitoring_service.use_cases.verify_chain import VerifyChain


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """O Database vive em app.state (criado no lifespan) para os testes poderem trocá-lo"""
    async for session in request.app.state.db.session():
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_audit_event_repository(session: SessionDep) -> AuditEventRepository:
    return SqlAlchemyAuditEventRepository(session)


AuditEventRepositoryDep = Annotated[AuditEventRepository, Depends(get_audit_event_repository)]


def get_ingest_audit_event(request: Request, events: AuditEventRepositoryDep) -> IngestAuditEvent:
    return IngestAuditEvent(events, clock=request.app.state.clock)


IngestDep = Annotated[IngestAuditEvent, Depends(get_ingest_audit_event)]


def get_list_audit_events(events: AuditEventRepositoryDep) -> ListAuditEvents:
    return ListAuditEvents(events)


ListDep = Annotated[ListAuditEvents, Depends(get_list_audit_events)]


def get_verify_chain(events: AuditEventRepositoryDep) -> VerifyChain:
    return VerifyChain(events)


VerifyChainDep = Annotated[VerifyChain, Depends(get_verify_chain)]


def get_list_my_activity(events: AuditEventRepositoryDep) -> ListMyActivity:
    return ListMyActivity(events)


MyActivityDep = Annotated[ListMyActivity, Depends(get_list_my_activity)]


def get_list_tenant_activity(events: AuditEventRepositoryDep) -> ListTenantActivity:
    return ListTenantActivity(events)


TenantActivityDep = Annotated[ListTenantActivity, Depends(get_list_tenant_activity)]
