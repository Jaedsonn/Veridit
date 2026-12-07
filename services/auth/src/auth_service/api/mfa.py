"""Rotas do segundo fator (`/auth/mfa/*`, #18): autenticadas pelo `mfa_token` no corpo"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from auth_service.dependencies import (
    CurrentUserDep,
    RequestContextDep,
    get_confirm_totp_setup_use_case,
    get_send_mfa_email_code_use_case,
    get_start_totp_setup_use_case,
    get_verify_mfa_use_case,
)
from auth_service.schemas import (
    MfaEnabledResponse,
    MfaTokenRequest,
    MfaVerifyRequest,
    RecoveryCodesResponse,
    SessionTotpConfirmRequest,
    TokenPairResponse,
    TotpConfirmRequest,
    TotpSetupResponse,
)
from auth_service.use_cases.mfa import (
    ConfirmTotpSetup,
    SendMfaEmailCode,
    StartTotpSetup,
    VerifyMfa,
)

router = APIRouter(prefix="/auth/mfa", tags=["mfa"])
# Mesmo setup para quem já tem sessão sem MFA; o gateway exige o JWT e injeta X-User-Id
session_router = APIRouter(prefix="/me/mfa", tags=["mfa"])


@router.post("/totp/setup", response_model=TotpSetupResponse, status_code=status.HTTP_200_OK)
async def totp_setup(
    payload: MfaTokenRequest,
    use_case: Annotated[StartTotpSetup, Depends(get_start_totp_setup_use_case)],
) -> TotpSetupResponse:
    """Só com o `mfa_token` do 1º acesso; chamar de novo troca o segredo ainda não confirmado"""
    result = await use_case.execute(payload.mfa_token)
    return TotpSetupResponse(secret=result.secret, otpauth_uri=result.otpauth_uri)


@router.post("/totp/confirm", response_model=MfaEnabledResponse, status_code=status.HTTP_200_OK)
async def totp_confirm(
    payload: TotpConfirmRequest,
    ctx: RequestContextDep,
    use_case: Annotated[ConfirmTotpSetup, Depends(get_confirm_totp_setup_use_case)],
) -> MfaEnabledResponse:
    """Ativa o TOTP e já abre a sessão; os códigos de recuperação só aparecem aqui"""
    result = await use_case.execute(payload.mfa_token, payload.code, ctx)
    return MfaEnabledResponse(
        access_token=result.tokens.access_token,
        refresh_token=result.tokens.refresh_token,
        expires_in=result.tokens.expires_in,
        recovery_codes=list(result.recovery_codes),
    )


@router.post("/email/send", status_code=status.HTTP_202_ACCEPTED, response_class=Response)
async def email_send(
    payload: MfaTokenRequest,
    ctx: RequestContextDep,
    use_case: Annotated[SendMfaEmailCode, Depends(get_send_mfa_email_code_use_case)],
) -> Response:
    """Envia o código de 6 dígitos; dentro do cooldown o anterior continua valendo"""
    await use_case.execute(payload.mfa_token, ctx)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.post("/verify", response_model=TokenPairResponse, status_code=status.HTTP_200_OK)
async def verify(
    payload: MfaVerifyRequest,
    ctx: RequestContextDep,
    use_case: Annotated[VerifyMfa, Depends(get_verify_mfa_use_case)],
) -> TokenPairResponse:
    """`400 invalid_mfa_code` com as tentativas restantes; na 5ª falha, `401 mfa_locked`"""
    tokens = await use_case.execute(payload.mfa_token, payload.method, payload.code, ctx)
    return TokenPairResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.expires_in,
    )


@session_router.post(
    "/totp/setup", response_model=TotpSetupResponse, status_code=status.HTTP_200_OK
)
async def session_totp_setup(
    current_user: CurrentUserDep,
    use_case: Annotated[StartTotpSetup, Depends(get_start_totp_setup_use_case)],
) -> TotpSetupResponse:
    result = await use_case.execute_for_session(current_user.id)
    return TotpSetupResponse(secret=result.secret, otpauth_uri=result.otpauth_uri)


@session_router.post(
    "/totp/confirm", response_model=RecoveryCodesResponse, status_code=status.HTTP_200_OK
)
async def session_totp_confirm(
    payload: SessionTotpConfirmRequest,
    current_user: CurrentUserDep,
    ctx: RequestContextDep,
    use_case: Annotated[ConfirmTotpSetup, Depends(get_confirm_totp_setup_use_case)],
) -> RecoveryCodesResponse:
    codes = await use_case.execute_for_session(current_user.id, payload.code, ctx)
    return RecoveryCodesResponse(recovery_codes=list(codes))
