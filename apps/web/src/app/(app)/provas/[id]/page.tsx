import { notFound, redirect } from "next/navigation";
import { Suspense } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { buttonClasses } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { Spinner } from "@/components/ui/spinner";
import {
  UUID,
  evidenceDate,
  evidenceFile,
  evidenceTitle,
  fileLabel,
  timelineLabel,
  type EvidenceDetail,
} from "@/lib/evidence";
import { getEvidence, getTimeline } from "@/lib/evidence-api";
import { gatewayFetch } from "@/lib/gateway";
import type { Member } from "@/lib/organizations";
import { getCurrentUser, type Profile } from "@/lib/user";

import { CopyHash } from "./copy-hash";

function Preview({ proof }: { proof: EvidenceDetail }) {
  if (proof.kinds.includes("video")) {
    return (
      <video controls preload="metadata" className="w-full rounded-2 border border-border-1"
        src={evidenceFile(proof.evidence_id, "video", true)} aria-label="Gravação da página" />
    );
  }
  if (proof.kinds.includes("screenshot")) {
    // eslint-disable-next-line @next/next/no-img-element -- o BFF exige o cookie da pessoa
    return <img src={evidenceFile(proof.evidence_id, "screenshot", true)} alt={`Captura de ${proof.url}`}
      className="max-h-[32rem] w-full rounded-2 border border-border-1 object-contain object-top" />;
  }
  return null;
}

async function authorName(proof: EvidenceDetail, user: Profile): Promise<string> {
  if (user.id === proof.created_by_user_id) return user.name;
  if (user.active_tenant.kind === "organization") {
    const members = await gatewayFetch<Member[]>(`/api/organizations/${user.active_tenant.id}/members`);
    if (members.ok) {
      const author = members.data.find((member) => member.user_id === proof.created_by_user_id);
      if (author) return author.name;
    }
  }
  return `Usuário #${proof.created_by_user_id}`;
}

async function EvidenceDetailContent({ params }: {
  params: PageProps<"/provas/[id]">["params"];
}) {
  const { id } = await params;
  if (!UUID.test(id)) notFound();
  const [result, user, timeline] = await Promise.all([getEvidence(id), getCurrentUser(), getTimeline(id)]);
  if (!result.ok) {
    if (result.error.status === 401) redirect("/sessao/expirada");
    if (result.error.status === 404) notFound();
    return <Alert tone="error">{result.error.message}</Alert>;
  }
  const proof = result.data;
  const author = await authorName(proof, user);

  return (
    <>
      <PageHeader
        title={evidenceTitle(proof)}
        description={<span className="break-all">
          {proof.capture_source === "interactive" && "URL inicial declarada · "}{proof.url}
        </span>}
        meta={<Badge variant="success">Concluída</Badge>}
        back={{ href: "/provas", label: "Minhas provas" }}
        actions={
          <>
            {user.id === proof.created_by_user_id && (
              <a className={buttonClasses("secondary")} href={evidenceFile(id, "report")}>Gerar relatório (PDF)</a>
            )}
            <a className={buttonClasses()} href={evidenceFile(id, "package")}>Baixar pacote (.zip)</a>
          </>
        }
      />
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,0.8fr)]">
        <Card className="flex flex-col gap-4">
          <CardHeader title="Prévia" />
          <Preview proof={proof} />
          <div className="flex flex-wrap gap-2">
            {proof.files.map((file) => (
              <a key={file.kind} href={evidenceFile(id, file.kind)} className={buttonClasses("secondary")}>
                Baixar {fileLabel[file.kind].toLowerCase()}
              </a>
            ))}
          </div>
        </Card>
        <Card className="flex flex-col gap-5">
          <CardHeader title="Dados do registro" />
          <dl className="grid gap-3 text-sm">
            {Object.entries({
              Identificador: id,
              Responsável: author,
              ...(proof.capture_source === "interactive"
                ? {
                    Origem: "Aba compartilhada pela pessoa",
                    "Início informado": evidenceDate(proof.started_at),
                    "Fim informado": evidenceDate(proof.finished_at),
                    "Armazenada em": evidenceDate(proof.created_at),
                  }
                : { Início: evidenceDate(proof.started_at), Fim: evidenceDate(proof.finished_at) }),
              "Retenção até": evidenceDate(proof.retention_until),
              Imagens: proof.images,
              Vídeos: proof.videos,
              Tipos: proof.kinds.map((kind) => fileLabel[kind]).join(", "),
            }).map(([label, value]) => (
              <div key={label}><dt className="font-semibold">{label}</dt><dd className="break-words text-body-sm">{value}</dd></div>
            ))}
          </dl>
          <div className="flex flex-col gap-2">
            <h3 className="font-bold">SHA-256 da prova</h3>
            <CopyHash hash={proof.manifest_sha256} />
          </div>
        </Card>
      </div>
      <Card aria-labelledby="linha-do-tempo" className="flex flex-col gap-4">
        <CardHeader
          titleId="linha-do-tempo"
          title="Linha do tempo"
          description="Pedido, armazenamento, visualizações e downloads desta prova."
        />
        {timeline === null ? (
          <p className="text-body-sm">A linha do tempo está indisponível no momento.</p>
        ) : timeline.length === 0 ? (
          <p className="text-body-sm">Nenhum evento registrado ainda.</p>
        ) : (
          <ol className="flex flex-col gap-2 text-sm">
            {timeline.map((event, index) => (
              <li key={`${event.occurred_at}-${index}`} className="flex flex-col gap-0.5 sm:flex-row sm:gap-4">
                <time dateTime={event.occurred_at} className="tabular-nums text-body-sm sm:w-40 sm:shrink-0">
                  {evidenceDate(event.occurred_at)}
                </time>
                <span className="font-medium">
                  {timelineLabel(event.action)}
                  {event.outcome === "failure" && " (sem sucesso)"}
                </span>
              </li>
            ))}
          </ol>
        )}
      </Card>
    </>
  );
}

export default function ProvaPage(props: PageProps<"/provas/[id]">) {
  return (
    <div className="flex flex-col gap-6">
      <Suspense fallback={<Spinner label="Carregando prova" />}><EvidenceDetailContent {...props} /></Suspense>
    </div>
  );
}
