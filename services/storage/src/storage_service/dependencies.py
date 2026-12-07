"""Composition root: liga as portas aos adapters; os testes trocam via create_app/app.state"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from storage_service.adapters.hashing import sha256_hasher
from storage_service.adapters.sqlalchemy_repo import SqlAlchemyEvidenceRepository
from storage_service.config import Settings
from storage_service.ports import Clock, EvidenceRepository, ObjectStore
from storage_service.use_cases.store_evidence import StoreEvidence
from veriditi_common.audit import AuditLoggerDep


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """O Database vive em app.state (criado no lifespan) para os testes poderem trocá-lo"""
    async for session in request.app.state.db.session():
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_settings_dep(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_clock(request: Request) -> Clock:
    clock: Clock = request.app.state.clock
    return clock


def get_object_store(request: Request) -> ObjectStore:
    store: ObjectStore = request.app.state.object_store
    return store


def get_repository(session: SessionDep) -> EvidenceRepository:
    return SqlAlchemyEvidenceRepository(session)


SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
ClockDep = Annotated[Clock, Depends(get_clock)]
ObjectStoreDep = Annotated[ObjectStore, Depends(get_object_store)]
RepositoryDep = Annotated[EvidenceRepository, Depends(get_repository)]


def get_store_evidence(
    store: ObjectStoreDep,
    repository: RepositoryDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> StoreEvidence:
    return StoreEvidence(
        store,
        repository,
        audit,
        clock,
        sha256_hasher,
        part_bytes=settings.upload_part_bytes,
        max_file_bytes=settings.max_evidence_file_bytes,
        system_version=settings.system_version,
    )


StoreEvidenceDep = Annotated[StoreEvidence, Depends(get_store_evidence)]
