"""TOTP com pyotp (RFC 6238): 6 dígitos, passos de 30 s, janela de ±1 passo (#18)"""

import hmac
from datetime import datetime

import pyotp


class PyOtpTotp:
    def new_secret(self) -> str:
        # 32 caracteres base32 = 160 bits, o tamanho da chave do HMAC-SHA1
        return pyotp.random_base32()

    def provisioning_uri(self, secret: str, *, account: str, issuer: str) -> str:
        return pyotp.TOTP(secret).provisioning_uri(name=account, issuer_name=issuer)

    def matching_step(self, secret: str, code: str, *, now: datetime) -> int | None:
        candidate = code.strip()
        if len(candidate) != 6 or not candidate.isdigit():
            return None
        totp = pyotp.TOTP(secret)
        current = totp.timecode(now)
        # Passo atual primeiro; depois a tolerância de relógio de ±30 s
        for step in (current, current - 1, current + 1):
            if hmac.compare_digest(totp.generate_otp(step), candidate):
                return step
        return None
