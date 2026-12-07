"""Dados de exemplo do preview dos templates (#33): só para ver o e-mail em dev, nunca enviados"""

import hashlib
from typing import Final

from pydantic import JsonValue

# SHA-256 de um arquivo de exemplo qualquer: só precisa ter o formato de um hash real
_SHA256: Final = hashlib.sha256(b"prova de exemplo do Veriditi").hexdigest()

SAMPLES: Final[dict[str, dict[str, JsonValue]]] = {
    "email_verification": {"name": "Ana Souza", "code": "042137", "expires_in_minutes": 15},
    "welcome": {"name": "Ana Souza"},
    "password_reset": {
        "name": "Ana Souza",
        "token": "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-_AbCdE",
        "expires_in_minutes": 30,
    },
    "password_changed": {"name": "Ana Souza"},
    "credits_low": {"balance": 1},
    "audit_anchor": {
        "checked_at": "2026-12-07T06:00:00Z",
        "valid": True,
        "checked": 1284,
        "last_id": 1284,
        "last_hash": _SHA256,
    },
    "mfa_code": {"name": "Ana Souza", "code": "731905", "expires_in_minutes": 10},
    "payment_receipt": {
        "name": "Ana Souza",
        "package": "Médio",
        "credits": 20,
        "amount_cents": 8000,
        "paid_at": "2026-11-19T12:30:00Z",
        "order_id": "0b6c3a6e-2b1e-4c9b-9a51-6f1d2d3e4f50",
    },
    "capture_receipt": {
        "title": "Publicação ofensiva no perfil",
        "url": "https://exemplo.com/perfil/publicacao/123",
        "type": "screenshot",
        "sha256": _SHA256,
        "evidence_id": "7d7c2a2e-1f3a-4f0e-8b0a-1c2d3e4f5a6b",
        "captured_at": "2026-11-20T15:00:00Z",
    },
    "capture_failed": {
        "title": "Publicação ofensiva no perfil",
        "url": "https://exemplo.com/perfil/publicacao/123",
        "type": "video",
        "reason": "O site não respondeu em 30 segundos.",
        "refunded_credits": 3,
    },
}
