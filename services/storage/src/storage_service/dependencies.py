"""Composition root: liga as portas aos adapters; os testes trocam via create_app/app.state"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from storage_service.adapters.hashing import sha256_hasher
from storage_service.adapters.report import render_report
from storage_service.adapters.sqlalchemy_repo import SqlAlchemyEvidenceRepository
from storage_service.config import Settings
from storage_service.ports import Clock, EvidenceRepository, ObjectStore, ReportProfile, Timeline
from storage_service.use_cases.query import EvidenceQueries, VerifyHash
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


def get_timeline(request: Request) -> Timeline:
    timeline: Timeline = request.app.state.timeline
    return timeline


def get_report_profile(request: Request) -> ReportProfile:
    profile: ReportProfile = request.app.state.report_profile
    return profile


def get_evidence_queries(
    repository: RepositoryDep,
    store: ObjectStoreDep,
    audit: AuditLoggerDep,
    clock: ClockDep,
    settings: SettingsDep,
    timeline: Annotated[Timeline, Depends(get_timeline)],
    profile: Annotated[ReportProfile, Depends(get_report_profile)],
) -> EvidenceQueries:
    return EvidenceQueries(
        repository,
        store,
        audit,
        sha256_hasher,
        clock,
        timeline,
        report_profile=profile,
        render_report=render_report,
        web_url=settings.web_url,
    )


EvidenceQueriesDep = Annotated[EvidenceQueries, Depends(get_evidence_queries)]


def get_verify_hash(
    repository: RepositoryDep, audit: AuditLoggerDep, clock: ClockDep
) -> VerifyHash:
    return VerifyHash(repository, audit, clock, hasher=sha256_hasher)


VerifyHashDep = Annotated[VerifyHash, Depends(get_verify_hash)]
