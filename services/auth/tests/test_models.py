from datetime import UTC, timedelta
from typing import Any

import pytest
from auth_test_data import user_columns
from sqlalchemy.exc import IntegrityError

from auth_service.models import (
    EmailVerificationCode,
    OabKind,
    OabRegistration,
    OabUf,
    PasswordResetToken,
    RefreshToken,
    RevokeReason,
    User,
    UserType,
)
from veriditi_common.db import Database
from veriditi_common.db_types import utcnow

OAB = ("12345", OabUf.BA, OabKind.PRINCIPAL)


async def test_created_at_comes_from_server_in_utc(db: Database) -> None:
    before = utcnow() - timedelta(seconds=1)
    async with db.session_factory() as session:
        user = User(**user_columns("ana@example.com"))
        session.add(user)
        await session.commit()
        await session.refresh(user)

    assert user.created_at.tzinfo is UTC
    assert before <= user.created_at <= utcnow() + timedelta(seconds=1)


async def test_duplicate_email_is_rejected(db: Database) -> None:
    async with db.session_factory() as session:
        session.add(User(**user_columns("dup@example.com", cpf_seed=1)))
        await session.commit()

        session.add(User(**user_columns("dup@example.com", cpf_seed=2)))
        with pytest.raises(IntegrityError):
            await session.commit()


def test_constraints_follow_naming_convention() -> None:
    user_names = {c.name for c in User.__table__.constraints}
    code_names = {c.name for c in EmailVerificationCode.__table__.constraints}
    refresh_names = {c.name for c in RefreshToken.__table__.constraints}
    reset_names = {c.name for c in PasswordResetToken.__table__.constraints}

    assert {
        "pk_users",
        "uq_users_email",
        "uq_users_cpf_hmac",
        "ck_users_active_requires_verified",
        "ck_users_oab_matches_type",
    } <= user_names
    # Saiu na 0009 (#64, D-U6)
    assert "uq_users_oab_uf_oab_number" not in user_names
    assert {
        "uq_oab_registrations_oab_uf_verified_number_oab_kind",
        "uq_oab_registrations_claim_user_id_oab_uf_oab_number_oab_kind",
        "uq_oab_registrations_active_of_user_id_oab_uf",
        "uq_oab_registrations_principal_of_user_id",
    } <= {c.name for c in OabRegistration.__table__.constraints}
    assert {
        "pk_email_verification_codes",
        "fk_email_verification_codes_user_id_users",
        "ck_email_verification_codes_attempts_non_negative",
    } <= code_names
    assert {
        "pk_refresh_tokens",
        "uq_refresh_tokens_token_hash",
        "fk_refresh_tokens_user_id_users",
        "ck_refresh_tokens_revocation_consistent",
    } <= refresh_names
    assert {
        "pk_password_reset_tokens",
        "uq_password_reset_tokens_token_hash",
        "fk_password_reset_tokens_user_id_users",
    } <= reset_names
    assert {ix.name for ix in PasswordResetToken.__table__.indexes} == {
        "ix_password_reset_tokens_user_id_consumed_at"
    }


def test_password_reset_is_the_last_revoke_reason() -> None:
    # Acrescentar no fim do ENUM é o ALTER instantâneo da migration 0005
    assert list(RevokeReason)[-1] is RevokeReason.PASSWORD_RESET


async def test_duplicate_reset_token_hash_is_rejected(db: Database) -> None:
    expires = utcnow() + timedelta(minutes=30)
    async with db.session_factory() as session:
        user = User(**user_columns("rt@example.com"))
        session.add(user)
        await session.flush()
        session.add(PasswordResetToken(user_id=user.id, token_hash="a" * 64, expires_at=expires))
        await session.commit()

        session.add(PasswordResetToken(user_id=user.id, token_hash="A" * 64, expires_at=expires))
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_duplicate_cpf_hmac_is_rejected(db: Database) -> None:
    async with db.session_factory() as session:
        session.add(User(**user_columns("a@example.com", cpf_seed=7)))
        await session.commit()

        session.add(User(**user_columns("b@example.com", cpf_seed=7)))
        with pytest.raises(IntegrityError, match="users.cpf_hmac"):
            await session.commit()


async def test_same_oab_in_two_accounts_is_accepted_in_users(db: Database) -> None:
    # Desde a 0009 (#64): a disputa vira reivindicação em oab_registrations, não 1062 em users
    lawyer = UserType.LAWYER
    async with db.session_factory() as session:
        session.add(User(**user_columns("a@example.com", user_type=lawyer, oab=OAB)))
        session.add(User(**user_columns("c@example.com", user_type=lawyer, oab=OAB)))
        await session.commit()


async def test_many_common_users_have_null_oab(db: Database) -> None:
    async with db.session_factory() as session:
        session.add_all(User(**user_columns(f"u{i}@example.com")) for i in range(3))
        await session.commit()


@pytest.mark.parametrize(
    ("user_type", "oab"),
    [
        (UserType.LAWYER, None),
        (UserType.COMMON, OAB),
        (UserType.LAWYER, ("12345", OabUf.BA, None)),
        (UserType.LAWYER, ("12345", None, OabKind.PRINCIPAL)),
    ],
)
async def test_check_requires_oab_iff_lawyer(db: Database, user_type: UserType, oab: Any) -> None:
    async with db.session_factory() as session:
        session.add(User(**user_columns("x@example.com", user_type=user_type, oab=oab)))
        with pytest.raises(IntegrityError, match="ck_users_oab_matches_type"):
            await session.commit()
