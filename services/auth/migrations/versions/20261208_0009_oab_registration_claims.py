"""oab registration claims and transferred situation ([S2-64], D-U6, docs/banco-de-dados.md §5.13)

Expand, sem perda de dado:
- a chave (UF, número, categoria) passa a valer só para a inscrição **verificada**: o número que
  outra conta já informou vira reivindicação pendente para o operador (ADR-030);
- a mesma pessoa não reivindica duas vezes a mesma inscrição (a rejeitada libera);
- sai o `uq_users_oab_uf_oab_number`, para o cadastro também virar reivindicação. As colunas
  `users.oab_*` e o `ck_users_oab_matches_type` ficam até o contract (D-U7);
- `transferred` entra no fim do ENUM de `oab_situation_periods.situation`.

O downgrade recria os dois UNIQUE antigos, que valem para **qualquer** status. Antes de qualquer
DDL ou UPDATE ele procura as linhas que colidiriam (mesma UF e número em `users`; mesma UF, número
e categoria em `oab_registrations`, inclusive `rejected`) e, se houver, falha listando os ids, sem
mudar nada. Corrigido o dado (só o `migrator` apaga: o `auth_svc` não tem DELETE), o downgrade
roda de novo do zero.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Coluna gerada que vale NULL fora da regra: o MySQL não tem índice único parcial
VERIFIED_NUMBER = "CASE WHEN status = 'verified' THEN oab_number END"
CLAIM_USER = "CASE WHEN status <> 'rejected' THEN user_id END"
OLD_SITUATIONS = ("active", "suspended", "licensed", "cancelled")
NEW_SITUATIONS = (*OLD_SITUATIONS, "transferred")


def upgrade() -> None:
    op.add_column(
        "oab_registrations",
        sa.Column(
            "verified_number",
            mysql.VARCHAR(6, charset="ascii", collation="ascii_bin"),
            sa.Computed(VERIFIED_NUMBER, persisted=True),
        ),
    )
    op.add_column(
        "oab_registrations",
        sa.Column("claim_user_id", mysql.BIGINT(), sa.Computed(CLAIM_USER, persisted=True)),
    )
    op.create_unique_constraint(
        op.f("uq_oab_registrations_oab_uf_verified_number_oab_kind"),
        "oab_registrations",
        ["oab_uf", "verified_number", "oab_kind"],
    )
    op.create_unique_constraint(
        op.f("uq_oab_registrations_claim_user_id_oab_uf_oab_number_oab_kind"),
        "oab_registrations",
        ["claim_user_id", "oab_uf", "oab_number", "oab_kind"],
    )
    op.drop_constraint(
        op.f("uq_oab_registrations_oab_uf_oab_number_oab_kind"), "oab_registrations", type_="unique"
    )
    op.drop_constraint(op.f("uq_users_oab_uf_oab_number"), "users", type_="unique")
    # Valor novo no fim do ENUM: ALTER instantâneo, sem reescrever a tabela
    op.alter_column(
        "oab_situation_periods",
        "situation",
        existing_type=mysql.ENUM(*OLD_SITUATIONS),
        type_=mysql.ENUM(*NEW_SITUATIONS),
        existing_nullable=False,
    )


# Duplicatas que impediriam os UNIQUE antigos; GROUP_CONCAT dá os ids para o operador agir
USERS_CONFLICTS = sa.text(
    "SELECT oab_uf, oab_number, GROUP_CONCAT(id ORDER BY id) FROM users "
    "WHERE oab_number IS NOT NULL GROUP BY oab_uf, oab_number HAVING COUNT(*) > 1"
)
REGISTRATION_CONFLICTS = sa.text(
    "SELECT oab_uf, oab_number, oab_kind, GROUP_CONCAT(id ORDER BY id) FROM oab_registrations "
    "GROUP BY oab_uf, oab_number, oab_kind HAVING COUNT(*) > 1"
)


def _check_downgrade_is_possible() -> None:
    """Falha antes de qualquer DDL: o DDL do MySQL não é transacional, e uma falha no meio
    deixaria um UNIQUE já criado (1061 na próxima tentativa)"""
    bind = op.get_bind()
    problems = [
        f"users.id {ids} com a OAB {uf}/{number}"
        for uf, number, ids in bind.execute(USERS_CONFLICTS)
    ] + [
        f"oab_registrations.id {ids} com {uf}/{number} ({kind})"
        for uf, number, kind, ids in bind.execute(REGISTRATION_CONFLICTS)
    ]
    if problems:
        raise RuntimeError(
            "Downgrade da 0009 recusado, nada foi alterado: os UNIQUE da 0008 dariam 1062 "
            "(Duplicate entry) e valem para qualquer status, inclusive rejected. Conflitos: "
            + "; ".join(problems)
            + ". Apague as linhas a mais como migrator e rode o downgrade de novo "
            "(docs/banco-de-dados.md §11)."
        )


def downgrade() -> None:
    _check_downgrade_is_possible()
    # Como na 0005: o valor novo vira o mais próximo antes de sair do ENUM
    op.execute(
        "UPDATE oab_situation_periods SET situation = 'cancelled' WHERE situation = 'transferred'"
    )
    op.alter_column(
        "oab_situation_periods",
        "situation",
        existing_type=mysql.ENUM(*NEW_SITUATIONS),
        type_=mysql.ENUM(*OLD_SITUATIONS),
        existing_nullable=False,
    )
    # Sem duplicatas (checado acima): qual conta perde a inscrição é decisão do operador
    op.create_unique_constraint(
        op.f("uq_users_oab_uf_oab_number"), "users", ["oab_uf", "oab_number"]
    )
    op.create_unique_constraint(
        op.f("uq_oab_registrations_oab_uf_oab_number_oab_kind"),
        "oab_registrations",
        ["oab_uf", "oab_number", "oab_kind"],
    )
    op.drop_constraint(
        op.f("uq_oab_registrations_claim_user_id_oab_uf_oab_number_oab_kind"),
        "oab_registrations",
        type_="unique",
    )
    op.drop_constraint(
        op.f("uq_oab_registrations_oab_uf_verified_number_oab_kind"),
        "oab_registrations",
        type_="unique",
    )
    op.drop_column("oab_registrations", "claim_user_id")
    op.drop_column("oab_registrations", "verified_number")
