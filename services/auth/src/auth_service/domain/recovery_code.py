"""Códigos de recuperação do MFA: gerados uma vez, guardados só como HMAC-SHA256 (#18)"""

import hashlib
import hmac
import secrets
from typing import Final

# Sem 0/O, 1/I/L: o usuário digita o código a partir de um papel ou de um .txt
ALPHABET: Final = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
GROUP: Final = 4


class RecoveryCodeService:
    def __init__(self, pepper: str, *, count: int = 10) -> None:
        if not pepper:
            raise ValueError("VERIFICATION_PEPPER não pode ser vazio.")
        self._pepper = pepper.encode("utf-8")
        self.count = count

    def generate(self) -> tuple[str, ...]:
        """`count` códigos distintos no formato XXXX-XXXX (~40 bits cada)"""
        codes: set[str] = set()
        while len(codes) < self.count:
            raw = "".join(secrets.choice(ALPHABET) for _ in range(2 * GROUP))
            codes.add(f"{raw[:GROUP]}-{raw[GROUP:]}")
        return tuple(sorted(codes))

    @staticmethod
    def normalize(code: str) -> str:
        """Aceita minúsculas, espaços e com ou sem o hífen"""
        return "".join(ch for ch in code.upper() if ch.isalnum())

    def hash(self, code: str) -> str:
        return hmac.new(self._pepper, self.normalize(code).encode(), hashlib.sha256).hexdigest()
