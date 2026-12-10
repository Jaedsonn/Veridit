"""Caso de uso direto: corrida de duas chamadas com a mesma captura e manifest canônico"""

import uuid
from datetime import UTC, datetime

import pytest

from storage_service.adapters.hashing import sha256_hasher
from storage_service.adapters.memory_store import InMemoryObjectStore
from storage_service.adapters.sqlalchemy_repo import SqlAlchemyEvidenceRepository
from storage_service.config import MIB
from storage_service.domain import CaptureMetadata, EvidenceAlreadyStoredError
from storage_service.use_cases.store_evidence import StoreEvidence, canonical_json
from veriditi_common.audit import InMemoryAuditLogger
from veriditi_common.db import Database

AT = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
CAPTURE = CaptureMetadata(
    capture_id=uuid.UUID("0b1f5e8a-6f53-4c55-9d43-1d2b9a6c7e10"),
    tenant_id=7,
    created_by_user_id=7,
    url="https://exemplo.com.br/",
    started_at=AT,
    finished_at=AT,
    user_agent="UA",
    egress_ip="203.0.113.20",
)


def test_canonical_json_is_sorted_compact_and_ascii() -> None:
    assert canonical_json({"b": 1, "a": {"d": "ç", "c": [2, 1]}}) == (
        b'{"a":{"c":[2,1],"d":"\\u00e7"},"b":1}'
    )


async def test_second_concurrent_upload_of_the_same_capture_is_rejected(
    db: Database, store: InMemoryObjectStore
) -> None:
    audit = InMemoryAuditLogger()

    def use_case(repository: SqlAlchemyEvidenceRepository) -> StoreEvidence:
        return StoreEvidence(
            store,
            repository,
            audit,
            lambda: AT,
            sha256_hasher,
            part_bytes=5 * MIB,
            max_file_bytes=MIB,
            system_version="t",
        )

    async for first_session in db.session():
        async for second_session in db.session():
            # As duas checagens passam antes de qualquer gravação
            first = await use_case(SqlAlchemyEvidenceRepository(first_session)).start(CAPTURE)
            second = await use_case(SqlAlchemyEvidenceRepository(second_session)).start(CAPTURE)
            for upload in (first, second):
                await upload.begin_file("html", "text/html")
                await upload.write(b"<p>oi</p>")
                await upload.end_file()

            await first.finish()
            with pytest.raises(EvidenceAlreadyStoredError):
                await second.finish()

    assert len([e for e in audit.events if e.action == "storage.evidence.stored"]) == 1
