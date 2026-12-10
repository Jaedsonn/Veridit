import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Suspense } from "react";

import { Badge } from "@/components/ui/badge";
import { buttonClasses } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { FileCheckIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { KIND_LABELS, actionLabel, getEvidence, getTimeline, isEvidenceKind } from "@/lib/evidences";
import { getMembers } from "@/lib/organizations";
import { getCurrentUser } from "@/lib/user";

import { CopyHash } from "./copy-hash";
import { Preview } from "./preview";

export const metadata: Metadata = { title: "Prova · Veriditi" };

const dateTime = new Intl.DateTimeFormat("pt-BR", {
  dateStyle: "short",
  timeStyle: "medium",
  timeZone: "America/Sao_Paulo",
});
const dateOnly = new Intl.DateTimeFormat("pt-BR", { dateStyle: "long", timeZone: "America/Sao_Paulo" });

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1 sm:flex-row sm:gap-4">
      <dt className="text-on-surface-2 sm:w-44 sm:shrink-0">{label}</dt>
      <dd className="min-w-0 break-words font-medium">{children}</dd>
    </div>
  );
}

async function Evidence({ params }: { params: PageProps<"/provas/[id]">["params"] }) {
  const { id } = await params;
  const [evidence, user, timeline] = await Promise.all([getEvidence(id), getCurrentUser(), getTimeline(id)]);
  if (!evidence) notFound();

  // Responsável: o e-mail só vem para o próprio autor; na organização o nome sai dos membros.
  let owner = evidence.owner_email;
  if (!owner) {
    const { kind, id: tenantId } = user.active_tenant;
    const names =
      kind === "organization" ? new Map((await getMembers(tenantId)).map((m) => [m.user_id, m.name])) : new Map();
    owner = names.get(evidence.created_by_user_id) ?? "Ex-membro";
  }

  // O manifest é interno do storage: a pessoa baixa os arquivos que ela capturou e o pacote.
  const files = evidence.files.filter((f) => isEvidenceKind(f.kind));

  return (
    <div className="flex flex-col gap-8">
      <Card aria-labelledby="dados-title" className="flex flex-col gap-6">
        <CardHeader
          titleId="dados-title"
          title={evidence.title ?? "Sem título"}
          icon={<FileCheckIcon />}
          description={evidence.url}
          action={<Badge variant="success">Concluída</Badge>}
          divider
        />
        <dl className="flex flex-col gap-3 text-sm">
          <Row label="Identificador">
            <span className="font-mono text-xs">{evidence.evidence_id}</span>
          </Row>
          <Row label="Início">{dateTime.format(new Date(evidence.started_at))}</Row>
          <Row label="Fim">{dateTime.format(new Date(evidence.finished_at))}</Row>
          <Row label="Tipos de dados">
            {evidence.kinds.filter(isEvidenceKind).map((k) => KIND_LABELS[k]).join(", ") || "—"}
          </Row>
          <Row label="Imagens">{evidence.images}</Row>
          <Row label="Vídeos">{evidence.videos}</Row>
          <Row label="Responsável">{owner}</Row>
          <Row label="Guarda até">{dateOnly.format(new Date(evidence.retention_until))}</Row>
        </dl>
      </Card>

      <Card aria-labelledby="hash-title" className="flex flex-col gap-4">
        <CardHeader
          titleId="hash-title"
          title="Hash da prova (SHA-256)"
          description="Identifica esta prova. Qualquer alteração nos arquivos muda o hash; confira em Verificar uma prova."
          divider
        />
        <CopyHash hash={evidence.manifest_sha256} label="o hash da prova" />
      </Card>

      <Card aria-labelledby="arquivos-title" className="flex flex-col gap-4">
        <CardHeader
          titleId="arquivos-title"
          title="Arquivos"
          description="Cada download é conferido pelo hash antes de ser entregue."
          action={
            <a href={`/provas/${evidence.evidence_id}/pacote`} className={buttonClasses("primary")}>
              Baixar pacote (.zip)
            </a>
          }
          divider
        />
        <ul className="flex flex-col divide-y divide-border-1">
          {files.map((f) => (
            <li key={f.kind} className="flex flex-col gap-2 py-3 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <span className="flex flex-col text-sm">
                  <span className="font-bold">{isEvidenceKind(f.kind) ? KIND_LABELS[f.kind] : f.kind}</span>
                  <span className="text-xs text-on-surface-2">
                    {f.content_type} · {formatSize(f.size_bytes)}
                  </span>
                </span>
                <span className="flex flex-wrap items-center gap-2">
                  {(f.kind === "screenshot" || f.kind === "video") && (
                    <Preview evidenceId={evidence.evidence_id} kind={f.kind} />
                  )}
                  <a
                    href={`/provas/${evidence.evidence_id}/arquivo?tipo=${f.kind}`}
                    className={buttonClasses("secondary")}
                  >
                    Baixar arquivo
                  </a>
                </span>
              </div>
              <CopyHash hash={f.sha256} label={`o hash do arquivo ${f.kind}`} />
            </li>
          ))}
        </ul>
      </Card>

      <Card aria-labelledby="linha-title" className="flex flex-col gap-4">
        <CardHeader
          titleId="linha-title"
          title="Linha do tempo"
          description="Pedido, armazenamento, visualizações e downloads desta prova."
          divider
        />
        {timeline === null ? (
          <p className="text-body-sm">Linha do tempo indisponível no momento.</p>
        ) : timeline.length === 0 ? (
          <p className="text-body-sm">Nenhum evento registrado ainda.</p>
        ) : (
          <ol className="flex flex-col gap-3 text-sm">
            {timeline.map((e, i) => (
              <li key={`${e.occurred_at}-${i}`} className="flex flex-col gap-0.5 sm:flex-row sm:gap-4">
                <time dateTime={e.occurred_at} className="text-on-surface-2 tabular-nums sm:w-44 sm:shrink-0">
                  {dateTime.format(new Date(e.occurred_at))}
                </time>
                <span className="font-medium">
                  {actionLabel(e.action)}
                  {e.outcome === "failure" && <> (sem sucesso)</>}
                </span>
              </li>
            ))}
          </ol>
        )}
      </Card>
    </div>
  );
}

export default function ProvaPage(props: PageProps<"/provas/[id]">) {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader title="Prova" back={{ href: "/provas", label: "Voltar para minhas provas" }} />
      <Suspense fallback={<Skeleton className="h-96 rounded-4" />}>
        <Evidence params={props.params} />
      </Suspense>
    </div>
  );
}
