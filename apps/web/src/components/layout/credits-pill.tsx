import Link from "next/link";

import { CoinsIcon } from "@/components/ui/icons";
import { getBalance } from "@/lib/credits";

/**
 * Atalho de saldo na topbar. Lê a carteira, então fica atrás de `<Suspense>`; se o
 * pagamento estiver fora do ar mostra só o atalho, sem número (RNF02).
 */
export async function CreditsPill() {
  const balance = await getBalance();
  const label =
    balance === null ? "Saldo indisponível" : `${balance} ${balance === 1 ? "crédito" : "créditos"}`;
  return (
    <Link
      href="/creditos"
      aria-label={`${label}. Ir para créditos`}
      className="inline-flex min-h-11 items-center gap-2 rounded-full border border-border-1 bg-surface-container-1 px-3 text-sm font-bold text-on-surface-1 shadow-1 transition-colors hover:border-brand hover:text-brand-strong sm:px-4"
    >
      <CoinsIcon className="size-4 text-brand" />
      {balance === null ? (
        <span className="text-on-surface-3">—</span>
      ) : (
        <>
          <span className="tabular-nums">{balance}</span>
          <span className="hidden text-on-surface-2 sm:inline">{balance === 1 ? "crédito" : "créditos"}</span>
        </>
      )}
    </Link>
  );
}

/** Mesma largura do atalho enquanto o saldo carrega, sem saltos no layout. */
export function CreditsPillFallback() {
  return (
    <span
      aria-hidden="true"
      className="inline-flex min-h-11 w-20 items-center rounded-full border border-border-1 bg-surface-container-2 sm:w-32"
    />
  );
}
