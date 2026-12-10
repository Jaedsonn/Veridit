"""Catálogo da D2 (global) e carteira do tenant: consultas sem efeito colateral"""

from typing import Final

from payment_service.domain import CreditPackage, LedgerEntry
from payment_service.ports import PackageRepository, WalletRepository

STATEMENT_LIMIT: Final = 50


class ListPackages:
    def __init__(self, packages: PackageRepository) -> None:
        self._packages = packages

    async def execute(self) -> list[CreditPackage]:
        return await self._packages.list_active()


class GetBalance:
    def __init__(self, wallets: WalletRepository) -> None:
        self._wallets = wallets

    async def execute(self, tenant_id: int) -> int:
        return await self._wallets.balance(tenant_id)


class GetStatement:
    def __init__(self, wallets: WalletRepository) -> None:
        self._wallets = wallets

    async def execute(
        self, tenant_id: int, *, limit: int = STATEMENT_LIMIT, before_id: int | None = None
    ) -> list[LedgerEntry]:
        return await self._wallets.statement(tenant_id, limit=limit, before_id=before_id)
