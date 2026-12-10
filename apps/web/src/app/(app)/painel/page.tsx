import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";
import { Suspense } from "react";

import { Badge } from "@/components/ui/badge";
import { buttonClasses } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { CoinsIcon, FileCheckIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { getBalance } from "@/lib/credits";
import { evidenceDate, evidenceTitle } from "@/lib/evidence";
import { getEvidencePage } from "@/lib/evidence-api";
import { can } from "@/lib/permissions";
import { getCurrentUser, tenantName } from "@/lib/user";

export const metadata: Metadata = { title: "Painel · Veriditi" };

async function Greeting() {
  const user = await getCurrentUser();
  const first = user.name.trim().split(/\s+/)[0];
  return <>Olá, {first}!</>;
}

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

async function MembersAction() {
  const user = await getCurrentUser();
  const { kind, id, role } = user.active_tenant;
  if (kind !== "organization" || !can(role, "members:manage")) return null;
  return (
    <Link href={`/organizacoes/${id}/membros`} className={buttonClasses("secondary")}>
      Gerenciar membros
    </Link>
  );
}

async function CreditBalance() {
  const balance = await getBalance();
  if (balance === null) {
    return <p className="text-body-sm">Saldo indisponível no momento.</p>;
  }
  return (
    <p className="flex items-baseline gap-2">
      <span className="text-metric tabular-nums">{balance}</span>
      <span className="font-bold text-on-surface-2">{balance === 1 ? "crédito" : "créditos"}</span>
      <span className="sr-only"> disponíveis</span>
    </p>
  );
}

function BalanceFallback() {
  return (
    <div className="flex flex-col gap-2">
      <Spinner label="Carregando saldo" className="sr-only" />
      <Skeleton className="h-9 w-36" />
    </div>
  );
}

async function RecentEvidence() {
  const result = await getEvidencePage({ limit: 3 });
  if (!result.ok) {
    if (result.error.status === 401) redirect("/sessao/expirada");
    return <p className="text-body-sm">As provas estão indisponíveis no momento.</p>;
  }
  const { items } = result.data;
  if (items.length === 0) return <EmptyState titleAs="h3" icon={<FileCheckIcon />} title="Nenhuma prova ainda" />;
  return (
    <ul className="divide-y divide-border-1">
      {items.map((proof) => (
        <li key={proof.evidence_id} className="flex flex-wrap gap-x-3 gap-y-1 py-3">
          <Link href={`/provas/${proof.evidence_id}`} className="min-w-0 flex-1 break-words font-bold text-brand-strong hover:underline">
            {evidenceTitle(proof)}
          </Link>
          <time className="text-body-sm" dateTime={proof.finished_at}>{evidenceDate(proof.finished_at)}</time>
        </li>
      ))}
    </ul>
  );
}

export default function PainelPage() {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader
        title={
          <Suspense fallback="Olá!">
            <Greeting />
          </Suspense>
        }
        description="Bem-vindo(a) ao Veriditi. Acompanhe seu saldo e suas provas digitais."
        meta={
          <Suspense fallback={null}>
            <TenantBadge />
          </Suspense>
        }
      />

      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <Card aria-labelledby="creditos-title" className="flex flex-col gap-5">
          <CardHeader
            titleId="creditos-title"
            title="Saldo de créditos"
            icon={<CoinsIcon />}
            description="Cada registro de ocorrência usa créditos da sua carteira."
          />
          <div className="rounded-3 bg-surface-container-2 px-5 py-4">
            <Suspense fallback={<BalanceFallback />}>
              <CreditBalance />
            </Suspense>
          </div>
          <div className="mt-auto flex flex-wrap gap-3">
            <Suspense fallback={null}>
              <BuyCreditsAction />
            </Suspense>
            <Suspense fallback={null}>
              <MembersAction />
            </Suspense>
            <Link href="/creditos/extrato" className={buttonClasses("secondary")}>
              Ver extrato
            </Link>
          </div>
        </Card>

        <Card aria-labelledby="provas-title" className="flex flex-col gap-5">
          <CardHeader
            titleId="provas-title"
            title="Minhas provas"
            icon={<FileCheckIcon />}
            description="Capturas de tela e gravações com hash e trilha de auditoria."
          />
          <Suspense fallback={<Spinner label="Carregando últimas provas" />}>
            <RecentEvidence />
          </Suspense>
          <div className="mt-auto flex flex-wrap gap-3">
            <Link href="/capturas/nova" className={buttonClasses()}>Novo registro</Link>
            <Link href="/provas" className={buttonClasses("secondary")}>Ver todas</Link>
          </div>
        </Card>
      </div>
    </div>
  );
}
