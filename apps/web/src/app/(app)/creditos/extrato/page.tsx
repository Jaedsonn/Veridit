import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { buttonClasses } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader } from "@/components/ui/page-header";
import { Spinner } from "@/components/ui/spinner";
import { getStatement, type LedgerEntry } from "@/lib/credits";
import { creditsLabel } from "@/lib/money";

export const metadata: Metadata = { title: "Extrato de créditos · Veriditi" };

const dateTime = new Intl.DateTimeFormat("pt-BR", {
  dateStyle: "short",
  timeStyle: "short",
  timeZone: "America/Sao_Paulo",
});

const REASONS: Record<LedgerEntry["reason"], string> = {
  purchase: "Compra de créditos",
  capture: "Registro de ocorrência",
  refund: "Estorno",
  adjustment: "Ajuste",
};

function signed(n: number): string {
  return n > 0 ? `+${n}` : String(n);
}

const COLUMNS: DataTableColumn<LedgerEntry>[] = [
  { key: "date", header: "Data", cell: (e) => dateTime.format(new Date(e.created_at)) },
  { key: "reason", header: "Descrição", cell: (e) => <span className="font-medium">{REASONS[e.reason]}</span> },
  {
    key: "delta",
    header: "Créditos",
    align: "right",
    cell: (e) => signed(e.delta),
    cellClassName: (e) => (e.delta > 0 ? "font-bold text-success" : "font-bold text-error"),
  },
  { key: "balance", header: "Saldo após", align: "right", cell: (e) => e.balance_after },
];

async function Statement() {
  const { balance, entries } = await getStatement();
  return (
    <>
      <Card aria-labelledby="saldo-title" className="flex flex-col gap-1">
        <h2 id="saldo-title" className="label-mono">
          Saldo atual:
        </h2>
        <p className="text-metric">{creditsLabel(balance)}</p>
      </Card>
      {entries.length === 0 ? (
        <EmptyState
          title="Nenhum movimento ainda"
          description="As compras e os usos de créditos aparecem aqui."
          action={
            <Link href="/creditos" className={buttonClasses("primary")}>
              Comprar créditos
            </Link>
          }
        />
      ) : (
        <DataTable
          caption="Movimentos da carteira de créditos, do mais recente ao mais antigo"
          columns={COLUMNS}
          rows={entries}
          getRowKey={(e) => String(e.id)}
        />
      )}
    </>
  );
}

export default function ExtratoPage() {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader title="Extrato de créditos" back={{ href: "/creditos", label: "Voltar para créditos" }} />
      <Suspense fallback={<Spinner label="Carregando extrato" />}>
        <Statement />
      </Suspense>
    </div>
  );
}
