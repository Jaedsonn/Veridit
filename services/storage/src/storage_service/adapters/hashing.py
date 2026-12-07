"""Hasher padrão das provas: SHA-256 (ADR-011)"""

import hashlib

from storage_service.ports import Hasher


def sha256_hasher() -> Hasher:
    return hashlib.sha256()
