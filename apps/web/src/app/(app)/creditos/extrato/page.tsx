import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { buttonClasses } from "@/components/ui/button";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { CoinsIcon, HistoryIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { getStatement, type LedgerEntry } from "@/lib/credits";
import { creditsLabel } from "@/lib/money";
import { getMembers } from "@/lib/organizations";
import { can } from "@/lib/permissions";
import { getCurrentUser, tenantName } from "@/lib/user";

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

/** Tipo do movimento em selo: crédito (entrada), débito (uso), estorno e ajuste. */
const KINDS: Record<LedgerEntry["reason"], { label: string; variant: BadgeVariant }> = {
  purchase: { label: "Crédito", variant: "success" },
  capture: { label: "Débito", variant: "neutral" },
  refund: { label: "Estorno", variant: "brand" },
  adjustment: { label: "Ajuste", variant: "warning" },
};

function signed(n: number): string {
  return n > 0 ? `+${n}` : String(n);
}

const COLUMNS: DataTableColumn<LedgerEntry>[] = [
  { key: "date", header: "Data", cell: (e) => dateTime.format(new Date(e.created_at)) },
  { key: "reason", header: "Descrição", cell: (e) => <span className="font-medium">{REASONS[e.reason]}</span> },
  {
    key: "kind",
    header: "Tipo",
    cell: (e) => <Badge variant={KINDS[e.reason].variant}>{KINDS[e.reason].label}</Badge>,
  },
  {
    key: "delta",
    header: "Créditos",
    align: "right",
    cell: (e) => <span className="tabular-nums">{signed(e.delta)}</span>,
    cellClassName: (e) => (e.delta > 0 ? "font-bold text-success" : "font-bold text-error"),
  },
  {
    key: "balance",
    header: "Saldo após",
    align: "right",
    cell: (e) => <span className="tabular-nums">{e.balance_after}</span>,
  },
];

async function TenantBadge() {
  const user = await getCurrentUser();
  return <Badge variant="brand">{tenantName(user)}</Badge>;
}

async function BuyCreditsAction() {
  const user = await getCurrentUser();
  if (!can(user.active_tenant.role, "credits:purchase")) return null;
  return (
    <Link href="/creditos" className={buttonClasses("primary")}>
      Comprar créditos
    </Link>
  );
}

async function Statement() {
  const [{ balance, entries }, user] = await Promise.all([getStatement(), getCurrentUser()]);
  // Coluna só faz sentido com mais de uma pessoa movimentando a carteira (organização).
  let columns = COLUMNS;
  if (user.active_tenant.kind === "organization") {
    const members = await getMembers(user.active_tenant.id);
    const names = new Map(members.map((m) => [m.user_id, m.name]));
    columns = [
      ...COLUMNS,
      {
        key: "actor",
        header: "Quem",
        // Quem saiu da organização some da lista de membros, mas o movimento continua no extrato.
        cell: (e) => names.get(e.actor_user_id) ?? "Ex-membro",
      },
    ];
  }
  return (
    <>
      <Card aria-labelledby="saldo-title" className="flex items-center gap-4">
        <span
          aria-hidden="true"
          className="flex size-12 shrink-0 items-center justify-center rounded-3 bg-brand-soft text-brand [&_svg]:size-6"
        >
          <CoinsIcon />
        </span>
        <div className="flex flex-col">
          <h2 id="saldo-title" className="text-body-sm font-bold">
            Saldo atual
          </h2>
          <p className="text-metric tabular-nums">{creditsLabel(balance)}</p>
        </div>
      </Card>
      {entries.length === 0 ? (
        <EmptyState
          icon={<HistoryIcon />}
          title="Nenhum movimento ainda"
          description="As compras e os usos de créditos aparecem aqui."
          action={
            <Suspense fallback={null}>
              <BuyCreditsAction />
            </Suspense>
          }
        />
      ) : (
        <DataTable
          caption="Movimentos da carteira de créditos, do mais recente ao mais antigo"
          columns={columns}
          rows={entries}
          getRowKey={(e) => String(e.id)}
        />
      )}
    </>
  );
}

export default function ExtratoPage() {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader
        title="Extrato de créditos"
        description="Compras, usos e estornos da sua carteira, do mais recente ao mais antigo."
        back={{ href: "/creditos", label: "Voltar para créditos" }}
        meta={
          <Suspense fallback={null}>
            <TenantBadge />
          </Suspense>
        }
        actions={
          <Suspense fallback={null}>
            <BuyCreditsAction />
          </Suspense>
        }
      />
      <Suspense
        fallback={
          <div className="flex flex-col gap-6">
            <Spinner label="Carregando extrato" className="sr-only" />
            <Skeleton className="h-28 rounded-4" />
            <Skeleton className="h-72 rounded-4" />
          </div>
        }
      >
        <Statement />
      </Suspense>
    </div>
  );
}
