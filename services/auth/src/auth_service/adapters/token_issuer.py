"""Adaptador de emissão e hash de tokens de sessão com PyJWT (RS256) e CSPRNG (#9)"""

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Any

import jwt

from auth_service.domain.errors import InvalidMfaTokenError
from veriditi_common.tenancy import TenantContext


class PyJwtTokenIssuer:
    """Emite Access Tokens JWT assinados com RS256 e Refresh Tokens opacos de 32 bytes (#9)

    Por que RS256: apenas o serviço `auth` detém a chave privada para assinar tokens;
    o API Gateway precisa apenas da chave pública para validá-los, reduzindo a
    superfície de ataque (princípio do menor privilégio — RNF01).
    """

    def __init__(
        self,
        *,
        private_key_pem: str,
        public_key_pem: str | None = None,
        issuer: str = "veriditi-auth",
        audience: str = "veriditi",
        access_ttl_seconds: int = 900,
        refresh_ttl_days: int = 7,
        mfa_audience: str = "mfa",
        mfa_ttl_seconds: int = 300,
    ) -> None:
        self._private_key = private_key_pem
        self._public_key = public_key_pem
        self._issuer = issuer
        self._audience = audience
        self._access_ttl_seconds = access_ttl_seconds
        self._refresh_ttl_days = refresh_ttl_days
        if mfa_audience == audience:
            raise ValueError("O aud do mfa_token precisa ser diferente do aud da sessão")
        self._mfa_audience = mfa_audience
        self._mfa_ttl_seconds = mfa_ttl_seconds

    @property
    def access_ttl_seconds(self) -> int:
        return self._access_ttl_seconds

    @property
    def refresh_ttl_days(self) -> int:
        return self._refresh_ttl_days

    def issue_access_token(
        self,
        *,
        user_id: int,
        email: str,
        now: datetime,
        tenant: TenantContext,
        session_id: uuid.UUID | None = None,
    ) -> str:
        exp = now + timedelta(seconds=self._access_ttl_seconds)
        payload: dict[str, Any] = {
            "sub": str(user_id),
            "email": email,
            "iat": int(now.timestamp()),
            "exp": int(exp.timestamp()),
            "jti": str(uuid.uuid4()),
            "iss": self._issuer,
            "aud": self._audience,
            # O gateway exige os dois juntos: `tid` número e `trole` texto (#106)
            "tid": tenant.tenant_id,
            "trole": tenant.role.value,
        }
        if session_id is not None:
            payload["sid"] = str(session_id)
        return jwt.encode(payload, self._private_key, algorithm="RS256")

    def issue_mfa_token(self, *, user_id: int, challenge_id: uuid.UUID, now: datetime) -> str:
        """Sem `email` nem `sid`: só serve para /auth/mfa/*; o estado fica em `mfa_challenges`"""
        exp = now + timedelta(seconds=self._mfa_ttl_seconds)
        payload: dict[str, Any] = {
            "sub": str(user_id),
            "iat": int(now.timestamp()),
            "exp": int(exp.timestamp()),
            "jti": str(challenge_id),
            "iss": self._issuer,
            "aud": self._mfa_audience,
        }
        return jwt.encode(payload, self._private_key, algorithm="RS256")

    def decode_mfa_token(self, token: str, *, now: datetime) -> tuple[int, uuid.UUID]:
        if not self._public_key:
            raise RuntimeError("Chave pública JWT não configurada.")
        try:
            # O exp é conferido contra o relógio injetado, não o do sistema
            claims: dict[str, Any] = jwt.decode(
                token,
                self._public_key,
                algorithms=["RS256"],
                issuer=self._issuer,
                audience=self._mfa_audience,
                options={"verify_exp": False, "require": ["sub", "jti", "exp", "aud", "iss"]},
            )
            if int(claims["exp"]) <= int(now.timestamp()):
                raise InvalidMfaTokenError()
            return int(claims["sub"]), uuid.UUID(str(claims["jti"]))
        except (jwt.PyJWTError, ValueError, TypeError):
            raise InvalidMfaTokenError() from None

    def decode_access_token(self, token: str) -> dict[str, Any]:
        """Utilitário para inspeção/validação em testes usando a chave pública RS256"""
        if not self._public_key:
            raise RuntimeError("Chave pública JWT não configurada.")
        result: dict[str, Any] = jwt.decode(
            token,
            self._public_key,
            algorithms=["RS256"],
            issuer=self._issuer,
            audience=self._audience,
            options={"verify_iat": False, "verify_exp": False},
        )
        return result

    def generate_refresh_token(self) -> tuple[str, str]:
        raw_token = secrets.token_urlsafe(32)
        return raw_token, self.hash_refresh_token(raw_token)

    def hash_refresh_token(self, raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
