"""Casos de uso do serviço de Autenticação (camada de aplicação)"""

from auth_service.use_cases.authenticate_user import (
    AuthenticateUser,
    LoginCommand,
    LogoutCommand,
    LogoutUser,
    RefreshCommand,
    RefreshSession,
    SwitchContext,
    SwitchContextCommand,
)
from auth_service.use_cases.oab_registrations import (
    AddOabRegistration,
    AddOabRegistrationCommand,
    EvidenceKind,
    ListOabRegistrations,
    OabReviewResult,
    OperatorEvidence,
    ReviewDecision,
    ReviewOabRegistration,
    ReviewOabRegistrationCommand,
    TransferOabRegistration,
    TransferOabRegistrationCommand,
)
from auth_service.use_cases.password_reset import (
    RequestPasswordReset,
    RequestPasswordResetCommand,
    ResetPassword,
    ResetPasswordCommand,
)
from auth_service.use_cases.profile import (
    ChangePassword,
    ChangePasswordCommand,
    GetProfile,
    ProfileView,
    UpdateProfile,
    UpdateProfileCommand,
)
from auth_service.use_cases.register_user import RegisterCommand, RegisterUser
from auth_service.use_cases.verify_email import (
    ResendVerificationCode,
    ResendVerificationCommand,
    VerifyEmail,
    VerifyEmailCommand,
)

__all__ = [
    "AddOabRegistration",
    "AddOabRegistrationCommand",
    "AuthenticateUser",
    "EvidenceKind",
    "ListOabRegistrations",
    "OabReviewResult",
    "OperatorEvidence",
    "ReviewDecision",
    "ReviewOabRegistration",
    "ReviewOabRegistrationCommand",
    "TransferOabRegistration",
    "TransferOabRegistrationCommand",
    "ChangePassword",
    "ChangePasswordCommand",
    "GetProfile",
    "ProfileView",
    "LoginCommand",
    "LogoutCommand",
    "LogoutUser",
    "RefreshCommand",
    "RefreshSession",
    "SwitchContext",
    "SwitchContextCommand",
    "RegisterCommand",
    "RegisterUser",
    "RequestPasswordReset",
    "RequestPasswordResetCommand",
    "ResendVerificationCode",
    "ResendVerificationCommand",
    "ResetPassword",
    "ResetPasswordCommand",
    "UpdateProfile",
    "UpdateProfileCommand",
    "VerifyEmail",
    "VerifyEmailCommand",
]
