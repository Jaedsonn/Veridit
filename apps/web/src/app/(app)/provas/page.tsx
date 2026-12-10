import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { Badge } from "@/components/ui/badge";
import { buttonClasses } from "@/components/ui/button";
import { cn } from "@/components/ui/cn";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { FileCheckIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import {
  EVIDENCE_KINDS,
  KIND_LABELS,
  getEvidencePage,
  isEvidenceKind,
  type EvidenceKind,
  type EvidenceSummary,
} from "@/lib/evidences";
import { getMembers } from "@/lib/organizations";
import { getCurrentUser, tenantName } from "@/lib/user";

export const metadata: Metadata = { title: "Minhas provas · Veriditi" };

const dateTime = new Intl.DateTimeFormat("pt-BR", {
  dateStyle: "short",
  timeStyle: "short",
  timeZone: "America/Sao_Paulo",
});

function kindsLabel(kinds: string[]): string {
  const labels = kinds.filter(isEvidenceKind).map((k) => KIND_LABELS[k]);
  return labels.length ? labels.join(", ") : "—";
}

function href(params: { kind?: EvidenceKind; cursor?: string }) {
  const q = new URLSearchParams();
  if (params.kind) q.set("tipo", params.kind);
  if (params.cursor) q.set("cursor", params.cursor);
  const s = q.toString();
  return s ? `/provas?${s}` : "/provas";
}

async function TenantBadge() {
  const user = await getCurrentUser();
  return <Badge variant="brand">{tenantName(user)}</Badge>;
}

function KindFilter({ active }: { active?: EvidenceKind }) {
  const items: { label: string; kind?: EvidenceKind }[] = [
    { label: "Todas" },
    ...EVIDENCE_KINDS.map((k) => ({ label: KIND_LABELS[k], kind: k })),
  ];
  return (
    <nav aria-label="Filtrar por tipo" className="flex flex-wrap gap-2">
      {items.map((i) => {
        const current = i.kind === active;
        return (
          <Link
            key={i.label}
            href={href({ kind: i.kind })}
            aria-current={current ? "true" : undefined}
            className={cn(buttonClasses(current ? "primary" : "secondary"), "min-h-9 px-4 text-sm")}
          >
            {i.label}
          </Link>
        );
      })}
    </nav>
  );
}

async function Evidences({ kind, cursor }: { kind?: EvidenceKind; cursor?: string }) {
  const [page, user] = await Promise.all([getEvidencePage({ kind, cursor }), getCurrentUser()]);
  const { kind: tenantKind, id } = user.active_tenant;
  const inOrganization = tenantKind === "organization";

  if (page.items.length === 0) {
    return (
      <EmptyState
        icon={<FileCheckIcon />}
        title={kind ? "Nenhuma prova deste tipo" : "Nenhuma prova ainda"}
        description={
          kind
            ? "Tente outro filtro para ver as demais provas."
            : "Quando a captura estiver disponível, suas provas aparecerão aqui com o hash SHA-256 para conferência."
        }
        action={
          kind ? (
            <Link href="/provas" className={buttonClasses("secondary")}>
              Ver todas
            </Link>
          ) : undefined
        }
      />
    );
  }

  // Na organização a lista mistura as provas de todos os membros: mostra quem pediu cada uma.
  const names = inOrganization
    ? new Map((await getMembers(id)).map((m) => [m.user_id, m.name]))
    : new Map<number, string>();

  const columns: DataTableColumn<EvidenceSummary>[] = [
    {
      key: "title",
      header: "Título",
      cell: (e) => (
        <span className="flex flex-col">
          <Link href={`/provas/${e.evidence_id}`} className="font-medium text-brand-strong hover:underline">
            {e.title ?? "Sem título"}
          </Link>
          <span className="max-w-xs truncate text-xs text-on-surface-2" title={e.url}>
            {e.url}
          </span>
        </span>
      ),
    },
    { key: "kinds", header: "Tipo", cell: (e) => kindsLabel(e.kinds) },
    { key: "started", header: "Início", cell: (e) => dateTime.format(new Date(e.started_at)) },
    { key: "finished", header: "Fim", cell: (e) => dateTime.format(new Date(e.finished_at)) },
    {
      key: "status",
      header: "Status",
      // Só existe prova depois de concluída; captura em andamento é outra consulta.
      cell: () => <Badge variant="success">Concluída</Badge>,
    },
    ...(inOrganization
      ? [
          {
            key: "owner",
            header: "Quem",
            cell: (e: EvidenceSummary) => names.get(e.created_by_user_id) ?? "Ex-membro",
          },
        ]
      : []),
  ];

  return (
    <div className="flex flex-col gap-4">
      <DataTable
        caption="Provas registradas, da mais recente à mais antiga"
        columns={columns}
        rows={page.items}
        getRowKey={(e) => e.evidence_id}
      />
      <div className="flex flex-wrap items-center gap-3">
        {cursor && (
          <Link href={href({ kind })} className={buttonClasses("secondary")}>
            Voltar ao início
          </Link>
        )}
        {page.next_cursor && (
          <Link href={href({ kind, cursor: page.next_cursor })} className={buttonClasses("secondary")}>
            Próxima página
          </Link>
        )}
      </div>
    </div>
  );
}

async function EvidencesSection({ searchParams }: { searchParams: PageProps<"/provas">["searchParams"] }) {
  const sp = await searchParams;
  const tipo = typeof sp.tipo === "string" ? sp.tipo : undefined;
  const cursor = typeof sp.cursor === "string" && sp.cursor ? sp.cursor : undefined;
  const kind = isEvidenceKind(tipo) ? tipo : undefined;
  return (
    <>
      <KindFilter active={kind} />
      <Suspense
        key={`${kind}-${cursor}`}
        fallback={
          <div className="flex flex-col gap-4">
            <Spinner label="Carregando provas" className="sr-only" />
            <Skeleton className="h-72 rounded-4" />
          </div>
        }
      >
        <Evidences kind={kind} cursor={cursor} />
      </Suspense>
    </>
  );
}

export default function ProvasPage(props: PageProps<"/provas">) {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader
        title="Minhas provas"
        description="Capturas de tela e gravações com hash SHA-256 e trilha de auditoria."
        meta={
          <Suspense fallback={null}>
            <TenantBadge />
          </Suspense>
        }
        actions={
          <Link href="/capturas/nova" className={buttonClasses("primary")}>
            Nova captura
          </Link>
        }
      />
      <Suspense fallback={<Skeleton className="h-72 rounded-4" />}>
        <EvidencesSection searchParams={props.searchParams} />
      </Suspense>
    </div>
  );
}
