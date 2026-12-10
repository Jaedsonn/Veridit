import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";
import { Suspense } from "react";

import { Card, CardHeader } from "@/components/ui/card";
import { CoinsIcon, LockIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { TextLink } from "@/components/ui/text-link";
import { getPackages } from "@/lib/credits";
import { creditsLabel, formatBRL } from "@/lib/money";
import { can } from "@/lib/permissions";
import { getCurrentUser } from "@/lib/user";

import { PurchaseStepper } from "../../purchase-stepper";
import { BillingForm } from "./billing-form";

export const metadata: Metadata = { title: "Comprar créditos · Veriditi" };

async function Checkout({ params }: { params: Promise<{ pacote: string }> }) {
  const { pacote } = await params;
  const [packages, user] = await Promise.all([getPackages(), getCurrentUser()]);
  // Quem não tem `credits:purchase` não chega ao checkout nem pela URL direta.
  if (!can(user.active_tenant.role, "credits:purchase")) redirect("/creditos");
  const selected = packages.find((p) => p.code === pacote);
  if (!selected) notFound();

  return (
    <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
      <Card aria-labelledby="faturamento-title" className="flex flex-col gap-6 lg:order-1">
        <CardHeader
          titleId="faturamento-title"
          title="Dados de faturamento"
          description="Usados na cobrança. O CPF vai só para o pagamento e fica guardado apenas mascarado."
          divider
        />
        <BillingForm
          packageCode={selected.code}
          idempotencyKey={crypto.randomUUID()}
          defaults={{ name: user.name, email: user.email }}
        />
      </Card>

      <aside aria-labelledby="resumo-title" className="lg:sticky lg:top-24 lg:order-2">
        <Card className="flex flex-col gap-5">
          <CardHeader titleId="resumo-title" title="Resumo do pedido" icon={<CoinsIcon />} />
          <dl className="flex flex-col gap-3 text-sm">
            <div className="flex justify-between gap-3">
              <dt className="text-on-surface-2">Pacote</dt>
              <dd className="font-bold">{selected.name}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-on-surface-2">Créditos</dt>
              <dd className="font-bold">{creditsLabel(selected.credits)}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-on-surface-2">Valor por crédito</dt>
              <dd className="font-bold">{formatBRL(selected.unit_price_cents)}</dd>
            </div>
            <div className="flex items-baseline justify-between gap-3 border-t border-border-1 pt-3">
              <dt className="font-bold">Total</dt>
              <dd className="text-metric tabular-nums">{formatBRL(selected.price_cents)}</dd>
            </div>
          </dl>
          <p className="flex items-start gap-2 text-body-sm">
            <LockIcon className="mt-0.5 size-4 text-on-surface-3" />
            Pagamento por PIX. Os créditos entram na carteira assim que o pagamento é confirmado.
          </p>
          <TextLink href="/creditos" className="text-sm">
            Trocar de pacote
          </TextLink>
        </Card>
      </aside>
    </div>
  );
}

function CheckoutFallback() {
  return (
    <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
      <Spinner label="Carregando pacote" className="sr-only" />
      <Skeleton className="h-[36rem] rounded-4" />
      <Skeleton className="h-72 rounded-4" />
    </div>
  );
}

export default function ComprarPage({ params }: PageProps<"/creditos/comprar/[pacote]">) {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader title="Comprar créditos" back={{ href: "/creditos", label: "Voltar para os pacotes" }} />
      <PurchaseStepper current={2} />
      <Suspense fallback={<CheckoutFallback />}>
        <Checkout params={params} />
      </Suspense>
    </div>
  );
}
