import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button, buttonClasses } from "@/components/ui/button";
import { cn } from "@/components/ui/cn";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { HistoryIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import {
  ACTIVITY_FILTERS,
  getActivity,
  isSecurityEvent,
  type Activity,
  type ActivityScope,
} from "@/lib/activity";
import { getMembers } from "@/lib/organizations";
import { can } from "@/lib/permissions";
import { getCurrentUser, tenantName } from "@/lib/user";

export const metadata: Metadata = { title: "Atividades · Veriditi" };

const dateTime = new Intl.DateTimeFormat("pt-BR", {
  dateStyle: "short",
  timeStyle: "medium",
  timeZone: "America/Sao_Paulo",
});

function href(params: { escopo?: ActivityScope; acao?: string; cursor?: number }) {
  const q = new URLSearchParams();
  if (params.escopo === "tenant") q.set("escopo", "organizacao");
  if (params.acao) q.set("acao", params.acao);
  if (params.cursor) q.set("cursor", String(params.cursor));
  const s = q.toString();
  return s ? `/atividades?${s}` : "/atividades";
}

async function TenantBadge() {
  const user = await getCurrentUser();
  return <Badge variant="brand">{tenantName(user)}</Badge>;
}

async function ActivityList({
  scope,
  action,
  cursor,
}: {
  scope: ActivityScope;
  action?: string;
  cursor?: number;
}) {
  const [result, user] = await Promise.all([getActivity(scope, { action, cursor }), getCurrentUser()]);
  if (!result.ok) {
    return (
      <Alert tone="error">
        {result.status === 403
          ? "Só quem administra a organização vê a trilha dela."
          : result.message || "O histórico está indisponível no momento."}
      </Alert>
    );
  }
  const { items, next_cursor: nextCursor } = result.data;

  if (items.length === 0) {
    return (
      <EmptyState
        icon={<HistoryIcon />}
        title="Nenhuma atividade encontrada"
        description={action ? "Nada com este filtro. Tente ver todas as atividades." : "As ações da conta aparecem aqui."}
        action={
          action ? (
            <Link href={href({ escopo: scope })} className={buttonClasses("secondary")}>
              Ver todas
            </Link>
          ) : undefined
        }
      />
    );
  }

  // Na trilha da organização o backend só diz quem agiu pelo id: o nome vem dos membros.
  const names =
    scope === "tenant" && user.active_tenant.kind === "organization"
      ? new Map((await getMembers(user.active_tenant.id)).map((m) => [m.user_id, m.name]))
      : new Map<number, string>();

  const columns: DataTableColumn<Activity>[] = [
    { key: "when", header: "Quando", cell: (a) => <span className="tabular-nums">{dateTime.format(new Date(a.occurred_at))}</span> },
    {
      key: "what",
      header: "O que aconteceu",
      cell: (a) => (
        <span className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{a.label}</span>
          {isSecurityEvent(a) && <Badge variant="warning">Atenção</Badge>}
        </span>
      ),
    },
    ...(scope === "tenant"
      ? [
          {
            key: "who",
            header: "Quem",
            cell: (a: Activity) => (a.actor_id ? (names.get(a.actor_id) ?? "Ex-membro") : "Sistema"),
          },
        ]
      : []),
    { key: "ip", header: "IP", cell: (a) => <span className="font-mono text-xs">{a.ip ?? "—"}</span> },
    {
      key: "result",
      header: "Resultado",
      cell: (a) =>
        a.outcome === "success" ? <Badge variant="success">Concluído</Badge> : <Badge variant="error">Recusado</Badge>,
    },
  ];

  return (
    <div className="flex flex-col gap-4">
      <DataTable
        caption={scope === "tenant" ? "Atividades da organização, da mais recente à mais antiga" : "Suas atividades, da mais recente à mais antiga"}
        columns={columns}
        rows={items}
        getRowKey={(a) => String(a.id)}
      />
      <div className="flex flex-wrap gap-3">
        {cursor && (
          <Link href={href({ escopo: scope, acao: action })} className={buttonClasses("secondary")}>
            Voltar ao início
          </Link>
        )}
        {nextCursor && (
          <Link href={href({ escopo: scope, acao: action, cursor: nextCursor })} className={buttonClasses("secondary")}>
            Próxima página
          </Link>
        )}
      </div>
    </div>
  );
}

async function ActivitySection({ searchParams }: { searchParams: PageProps<"/atividades">["searchParams"] }) {
  const sp = await searchParams;
  const user = await getCurrentUser();
  const { kind, role } = user.active_tenant;
  const canSeeTenant = kind === "organization" && can(role, "members:manage");

  const scope: ActivityScope = canSeeTenant && sp.escopo === "organizacao" ? "tenant" : "me";
  const acaoParam = typeof sp.acao === "string" ? sp.acao : undefined;
  const action = ACTIVITY_FILTERS.some((f) => f.action === acaoParam) ? acaoParam : undefined;
  const cursorNumber = typeof sp.cursor === "string" ? Number(sp.cursor) : NaN;
  const cursor = Number.isInteger(cursorNumber) && cursorNumber > 0 ? cursorNumber : undefined;

  return (
    <>
      {canSeeTenant && (
        <nav aria-label="Escopo do histórico" className="flex flex-wrap gap-2">
          {(
            [
              ["me", "Minhas ações"],
              ["tenant", "Toda a organização"],
            ] as const
          ).map(([key, label]) => (
            <Link
              key={key}
              href={href({ escopo: key })}
              aria-current={key === scope ? "true" : undefined}
              className={cn(buttonClasses(key === scope ? "primary" : "secondary"), "min-h-9 px-4 text-sm")}
            >
              {label}
            </Link>
          ))}
        </nav>
      )}

      {/* Formulário GET: o filtro vai na URL e funciona sem JavaScript */}
      <form method="get" action="/atividades" className="flex flex-wrap items-end gap-3">
        {scope === "tenant" && <input type="hidden" name="escopo" value="organizacao" />}
        <label className="flex flex-col gap-1 text-sm font-bold">
          Filtrar por tipo
          <Select name="acao" defaultValue={action ?? ""} className="min-w-64 font-normal">
            <option value="">Todas as atividades</option>
            {ACTIVITY_FILTERS.map((f) => (
              <option key={f.action} value={f.action}>
                {f.label}
              </option>
            ))}
          </Select>
        </label>
        <Button type="submit" variant="secondary">
          Filtrar
        </Button>
      </form>

      <Suspense
        key={`${scope}-${action}-${cursor}`}
        fallback={
          <div className="flex flex-col gap-4">
            <Spinner label="Carregando atividades" className="sr-only" />
            <Skeleton className="h-72 rounded-4" />
          </div>
        }
      >
        <ActivityList scope={scope} action={action} cursor={cursor} />
      </Suspense>
    </>
  );
}

export default function AtividadesPage(props: PageProps<"/atividades">) {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader
        title="Atividades"
        description="Entradas na conta, trocas de senha, compras, capturas e downloads, com data e IP."
        meta={
          <Suspense fallback={null}>
            <TenantBadge />
          </Suspense>
        }
      />
      <Suspense fallback={<Skeleton className="h-72 rounded-4" />}>
        <ActivitySection searchParams={props.searchParams} />
      </Suspense>
    </div>
  );
}
