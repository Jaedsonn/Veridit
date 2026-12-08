"""CLI do operador da plataforma: conferência manual das inscrições na OAB (#64, ADR-030)

Roda no container do auth, com o usuário de runtime (`auth_svc`) e a auditoria do monitoring:

    uv run python -m auth_service.cli oab-review --registration-id 12 --decision verified \\
        --inscribed-at 2019-03-01 --situation active --operator maria \\
        --evidence-kind cna_public_lookup --evidence "consulta CNA 2026-12-06 10:42"

    uv run python -m auth_service.cli oab-transfer --registration-id 12 --to-uf SP \\
        --number 123456 --inscribed-at 2019-03-01 --operator maria \\
        --evidence-kind document --evidence "certidao de transferencia protocolo 987"

Não existe rota HTTP equivalente: o `X-Internal-Token` não diz qual pessoa revisou.
"""

import argparse
import asyncio
import sys
from collections.abc import Callable, Sequence
from datetime import date
from typing import TextIO

import httpx

from auth_service.adapters.clock import SystemClock
from auth_service.adapters.repositories import (
    SqlAlchemyOabRegistrationRepository,
    SqlAlchemyUserRepository,
)
from auth_service.config import get_settings
from auth_service.domain.errors import DomainError, InvalidFieldError
from auth_service.domain.oab import OabRegistrationEntity, parse_oab_number, parse_oab_uf
from auth_service.models import OabPeriodSituation
from auth_service.ports import Clock
from auth_service.use_cases.oab_registrations import (
    EvidenceKind,
    OabReviewResult,
    OperatorEvidence,
    ReviewDecision,
    ReviewOabRegistration,
    ReviewOabRegistrationCommand,
    TransferOabRegistration,
    TransferOabRegistrationCommand,
    parse_evidence_ref,
)
from veriditi_common.audit import AuditLogger, HttpAuditLogger
from veriditi_common.db import Database
from veriditi_common.logging import configure_logging

EXIT_OK = 0
EXIT_DOMAIN_ERROR = 1
EXIT_USAGE = 2
MAX_OPERATOR = 64


def _bounded_text(limit: int) -> Callable[[str], str]:
    def parse(raw: str) -> str:
        cleaned = raw.strip()
        if not cleaned or len(cleaned) > limit:
            raise argparse.ArgumentTypeError(f"informe de 1 a {limit} caracteres")
        return cleaned

    return parse


def _evidence_ref(raw: str) -> str:
    try:
        return parse_evidence_ref(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _iso_date(raw: str) -> date:
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise argparse.ArgumentTypeError("use AAAA-MM-DD") from None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m auth_service.cli",
        description="Conferência manual das inscrições na OAB (ADR-030).",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def evidence_options(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--operator", required=True, type=_bounded_text(MAX_OPERATOR))
        sub.add_argument(
            "--evidence-kind", required=True, choices=[kind.value for kind in EvidenceKind]
        )
        # Referência (protocolo, data da consulta, nome do arquivo), nunca dados do CNA
        sub.add_argument("--evidence", required=True, type=_evidence_ref)

    review = commands.add_parser("oab-review", help="registra a conferência de uma inscrição")
    review.add_argument("--registration-id", required=True, type=int)
    review.add_argument(
        "--decision", required=True, choices=[decision.value for decision in ReviewDecision]
    )
    review.add_argument("--inscribed-at", type=_iso_date, help="data da inscrição na OAB")
    review.add_argument(
        "--situation",
        choices=[situation.value for situation in OabPeriodSituation],
        help="situação no CNA; omitida, a situação não muda",
    )
    evidence_options(review)

    transfer = commands.add_parser(
        "oab-transfer", help="transfere a inscrição principal para outra seccional"
    )
    transfer.add_argument("--registration-id", required=True, type=int)
    transfer.add_argument("--to-uf", required=True)
    transfer.add_argument("--number", required=True)
    transfer.add_argument(
        "--inscribed-at", required=True, type=_iso_date, help="data da primeira inscrição"
    )
    evidence_options(transfer)
    return parser


def _describe(registration: OabRegistrationEntity) -> str:
    return (
        f"Inscrição {registration.id} ({registration.uf}, {registration.kind}): "
        f"status={registration.status}, situação={registration.situation}"
    )


async def run(
    argv: Sequence[str],
    *,
    db: Database,
    audit: AuditLogger,
    clock: Clock,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
) -> int:
    """Executa um comando; separado do `main` para os testes trocarem banco, auditoria e relógio"""
    args = build_parser().parse_args(argv)
    evidence = OperatorEvidence(
        operator=args.operator, kind=EvidenceKind(args.evidence_kind), reference=args.evidence
    )
    try:
        async with db.session_factory() as session:
            registrations = SqlAlchemyOabRegistrationRepository(session)
            result: OabReviewResult
            if args.command == "oab-review":
                result = await ReviewOabRegistration(registrations, audit, clock).execute(
                    ReviewOabRegistrationCommand(
                        registration_id=args.registration_id,
                        decision=ReviewDecision(args.decision),
                        evidence=evidence,
                        inscribed_at=args.inscribed_at,
                        situation=OabPeriodSituation(args.situation) if args.situation else None,
                    )
                )
            else:
                result = await TransferOabRegistration(
                    SqlAlchemyUserRepository(session), registrations, audit, clock
                ).execute(
                    TransferOabRegistrationCommand(
                        registration_id=args.registration_id,
                        to_uf=parse_oab_uf(args.to_uf),
                        number=parse_oab_number(args.number),
                        inscribed_at=args.inscribed_at,
                        evidence=evidence,
                    )
                )
    except InvalidFieldError as exc:
        print(f"Erro: {exc.message}", file=err)
        return EXIT_USAGE
    except DomainError as exc:
        print(f"Erro: {exc.message}", file=err)
        return EXIT_DOMAIN_ERROR

    print(_describe(result.registration), file=out)
    for warning in result.warnings:
        print(f"Aviso: {warning}", file=err)
    return EXIT_OK


async def _main(argv: Sequence[str]) -> int:
    settings = get_settings()
    configure_logging(f"{settings.service_name}-cli", level=settings.log_level)
    db = Database(settings.database_url)
    try:
        async with httpx.AsyncClient() as http:
            audit = HttpAuditLogger(http, settings.monitoring_url, settings.internal_token)
            return await run(argv, db=db, audit=audit, clock=SystemClock())
    finally:
        await db.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    # Antes das configurações: `--help` e argumento inválido não precisam de banco nem de chaves
    build_parser().parse_args(args)
    return asyncio.run(_main(args))


if __name__ == "__main__":
    raise SystemExit(main())
