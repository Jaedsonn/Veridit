import Link from "next/link";
import { redirect } from "next/navigation";
import { Suspense } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { buttonClasses } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { FileCheckIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Spinner } from "@/components/ui/spinner";
import { captureLabel, captureStatusLabel, evidenceDate, evidenceFile, evidenceTitle, type CaptureType } from "@/lib/evidence";
import { getAuthorNames, getCaptures, getEvidencePage } from "@/lib/evidence-api";
import { getCurrentUser } from "@/lib/user";

async function RecentCaptures() {
  const captures = await getCaptures(10);
  if (!captures) return <Alert tone="warning">O andamento dos registros está indisponível.</Alert>;
  const unfinished = captures.items.filter((item) => !item.evidence_id);
  if (unfinished.length === 0) return null;

  return (
    <Card className="flex flex-col gap-4">
      <CardHeader title="Registros em andamento ou com falha" />
      <ul className="divide-y divide-border-1">
        {unfinished.map((item) => (
          <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
            <Link href={`/capturas/${item.id}`} className="break-all font-semibold text-brand-strong hover:underline">
              {item.title}
            </Link>
            <Badge variant={item.status === "failed" ? "error" : "warning"}>{captureStatusLabel[item.status]}</Badge>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function listLink(kind?: CaptureType, cursor?: string) {
  const query = new URLSearchParams();
  if (kind) query.set("tipo", kind);
  if (cursor) query.set("cursor", cursor);
  return query.size ? `/provas?${query}` : "/provas";
}

async function EvidenceList({ searchParams }: { searchParams: PageProps<"/provas">["searchParams"] }) {
  const query = await searchParams;
  const kind = query.tipo === "screenshot" || query.tipo === "video" ? query.tipo : undefined;
  const cursor = typeof query.cursor === "string" && query.cursor.length <= 200 ? query.cursor : undefined;
  const [result, user] = await Promise.all([getEvidencePage({ limit: 12, kind, cursor }), getCurrentUser()]);
  if (!result.ok) {
    if (result.error.status === 401) redirect("/sessao/expirada");
    return <Alert tone="error">{result.error.message}</Alert>;
  }
  const proofs = result.data;
  // Na organização a lista mistura as provas de todos os membros: mostra quem pediu cada uma.
  const authors = await getAuthorNames(user.active_tenant);

  return (
    <Card className="flex flex-col gap-5">
      <CardHeader title="Registros concluídos" />
      <nav aria-label="Filtrar provas" className="flex flex-wrap gap-2">
        {([undefined, "screenshot", "video"] as const).map((key) => (
          <Link
            key={key ?? "all"}
            href={listLink(key)}
            aria-current={key === kind ? "page" : undefined}
            className={buttonClasses(key === kind ? "primary" : "secondary")}
          >
            {key ? captureLabel[key] : "Todas"}
          </Link>
        ))}
      </nav>
      {proofs.items.length === 0 ? (
        <EmptyState icon={<FileCheckIcon />} title="Nenhuma prova encontrada" description="Aqui aparecem os registros concluídos desta conta." />
      ) : (
        <ul className="divide-y divide-border-1">
          {proofs.items.map((proof) => (
            <li key={proof.evidence_id} className="flex flex-wrap items-start gap-4 py-4">
              {proof.kinds.includes("screenshot") && (
                // eslint-disable-next-line @next/next/no-img-element -- o BFF exige o cookie da pessoa
                <img
                  width="120" height="80" loading="lazy" alt=""
                  src={evidenceFile(proof.evidence_id, "screenshot", true)}
                  className="h-20 w-30 shrink-0 rounded-2 border border-border-1 object-cover object-top"
                />
              )}
              <div className="min-w-0 flex-1">
                <Link href={`/provas/${proof.evidence_id}`} className="break-words font-bold text-brand-strong hover:underline">
                  {evidenceTitle(proof)}
                </Link>
                <p className="break-all text-body-sm">{proof.url}</p>
                <p className="text-body-sm">{proof.kinds.includes("video") ? captureLabel.video : captureLabel.screenshot}</p>
                <p className="text-body-sm">Início {evidenceDate(proof.started_at)} · Fim {evidenceDate(proof.finished_at)}</p>
                {user.active_tenant.kind === "organization" && (
                  <p className="text-body-sm">Por {authors.get(proof.created_by_user_id) ?? "ex-membro"}</p>
                )}
              </div>
              <Badge variant="success">Concluída</Badge>
            </li>
          ))}
        </ul>
      )}
      {(cursor || proofs.next_cursor) && (
        <nav className="flex flex-wrap gap-2" aria-label="Paginação dos registros">
          {cursor && <Link href={listLink(kind)} className={buttonClasses("secondary")}>Primeira página</Link>}
          {proofs.next_cursor && (
            <Link href={listLink(kind, proofs.next_cursor)} className={buttonClasses("secondary")}>Próxima página</Link>
          )}
        </nav>
      )}
    </Card>
  );
}

export default function ProvasPage({ searchParams }: PageProps<"/provas">) {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader title="Minhas provas" actions={<Link href="/capturas/nova" className={buttonClasses()}>Novo registro</Link>} />
      <Suspense fallback={<Spinner label="Carregando registros concluídos" />}>
        <EvidenceList searchParams={searchParams} />
      </Suspense>
      <Suspense fallback={null}><RecentCaptures /></Suspense>
    </div>
  );
}
