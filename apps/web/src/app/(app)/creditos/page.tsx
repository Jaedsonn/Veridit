import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { Badge } from "@/components/ui/badge";
import { buttonClasses } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { cn } from "@/components/ui/cn";
import { CheckIcon, CoinsIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { getBalance, getPackages, type CreditPackage } from "@/lib/credits";
import { creditsLabel, formatBRL } from "@/lib/money";
import { can } from "@/lib/permissions";
import { getCurrentUser, tenantName } from "@/lib/user";

import { PurchaseStepper } from "./purchase-stepper";

export const metadata: Metadata = { title: "Créditos · Veriditi" };

async function TenantBadge() {
  const user = await getCurrentUser();
  return <Badge variant="brand">{tenantName(user)}</Badge>;
}

async function Balance() {
  const balance = await getBalance();
  return (
    <Card aria-labelledby="saldo-title" className="flex flex-wrap items-center justify-between gap-4">
      <div className="flex items-center gap-4">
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
          <p className="text-metric tabular-nums">{balance === null ? "indisponível" : creditsLabel(balance)}</p>
        </div>
      </div>
      <Link href="/creditos/extrato" className={buttonClasses("secondary")}>
        Ver extrato
      </Link>
    </Card>
  );
}

/** Itens da lista vêm só dos dados do pacote: nada de promessa que o produto não cumpre. */
function packageBenefits(p: CreditPackage): string[] {
  return [
    `${creditsLabel(p.credits)} para registrar ocorrências`,
    `${formatBRL(p.unit_price_cents)} por crédito`,
    p.benefits,
    "Pagamento por PIX",
  ].filter(Boolean);
}

async function Packages() {
  const packages = await getPackages();
  return (
    <ul className="grid gap-6 pt-3 md:grid-cols-3">
      {packages.map((p) => (
        <li key={p.code} className="relative flex">
          {p.highlight && (
            <Badge variant="brand" className="absolute -top-3 left-1/2 z-10 -translate-x-1/2 px-3 py-1 shadow-1">
              Mais escolhido
            </Badge>
          )}
          <Card
            aria-labelledby={`pacote-${p.code}`}
            className={cn("flex flex-1 flex-col gap-5", p.highlight && "border-2 border-brand shadow-2")}
          >
            <div className="flex flex-col gap-1">
              <h3 id={`pacote-${p.code}`} className="text-section-title">
                {p.name}
              </h3>
              <p className="text-body-sm">{creditsLabel(p.credits)}</p>
            </div>
            <dl className="flex flex-col gap-1 border-y border-border-1 py-4">
              <dt className="sr-only">Preço</dt>
              <dd className="text-metric tabular-nums">{formatBRL(p.price_cents)}</dd>
              <dt className="sr-only">Valor por crédito</dt>
              <dd className="text-body-sm">{formatBRL(p.unit_price_cents)} por crédito</dd>
            </dl>
            <ul className="flex flex-1 flex-col gap-2.5 text-sm">
              {packageBenefits(p).map((b) => (
                <li key={b} className="flex items-start gap-2">
                  <CheckIcon className="mt-0.5 size-4 text-success" />
                  <span>{b}</span>
                </li>
              ))}
            </ul>
            <Link
              href={`/creditos/comprar/${p.code}`}
              className={buttonClasses(p.highlight ? "primary" : "secondary", true)}
              aria-label={`Comprar o pacote ${p.name}`}
            >
              Comprar
            </Link>
          </Card>
        </li>
      ))}
    </ul>
  );
}

function PackagesFallback() {
  return (
    <div className="grid gap-6 pt-3 md:grid-cols-3">
      <Spinner label="Carregando pacotes" className="sr-only" />
      {[0, 1, 2].map((i) => (
        <Skeleton key={i} className="h-96 rounded-4" />
      ))}
    </div>
  );
}

/** Esconde a compra de quem não tem `credits:purchase` (viewer/member, #111). */
async function PurchaseSection() {
  const user = await getCurrentUser();
  if (!can(user.active_tenant.role, "credits:purchase")) {
    return (
      <p className="text-body-sm">Só quem administra esta organização pode comprar créditos.</p>
    );
  }
  return (
    <>
      <div className="flex flex-col gap-4">
        <h2 id="pacotes-title" className="text-section-title">
          Escolha o pacote
        </h2>
        <PurchaseStepper current={1} />
      </div>
      <Suspense fallback={<PackagesFallback />}>
        <Packages />
      </Suspense>
    </>
  );
}

export default function CreditosPage() {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader
        title="Créditos"
        description="Cada registro de ocorrência usa créditos. Escolha um pacote, informe os dados de faturamento e pague com PIX."
        meta={
          <Suspense fallback={null}>
            <TenantBadge />
          </Suspense>
        }
      />
      <Suspense
        fallback={
          <div>
            <Spinner label="Carregando saldo" className="sr-only" />
            <Skeleton className="h-28 rounded-4" />
          </div>
        }
      >
        <Balance />
      </Suspense>
      <section aria-label="Compra de créditos" className="flex flex-col gap-6">
        <Suspense fallback={<PackagesFallback />}>
          <PurchaseSection />
        </Suspense>
      </section>
    </div>
  );
}
