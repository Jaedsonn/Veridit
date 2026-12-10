import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";
import { Suspense } from "react";

import { Alert } from "@/components/ui/alert";
import { Card, CardHeader } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { getOrder } from "@/lib/credits";
import { creditsLabel, formatBRL } from "@/lib/money";

import { SimulatedPayment } from "./simulated-payment";

export const metadata: Metadata = { title: "Pagamento simulado · Veriditi" };

/** Destino do "Pagar no Mercado Pago" quando o provedor é o sandbox: nada sai do ambiente. */
async function Simulated({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const order = await getOrder(id);
  if (!order) notFound();
  // Só o sandbox tem esta página; com o provedor real o pagamento acontece no Mercado Pago.
  if (order.provider !== "sandbox" || order.status !== "pending") redirect(`/creditos/pedidos/${order.id}`);

  return (
    <Card aria-labelledby="simulado-title" className="flex max-w-xl flex-col gap-6">
      <CardHeader
        titleId="simulado-title"
        title="Pagamento simulado (Mercado Pago)"
        description={`${order.package.name} · ${creditsLabel(order.credits)} · ${formatBRL(order.amount_cents)}`}
        divider
      />
      <Alert tone="info" title="Ambiente de demonstração">
        Esta página faz o papel do Mercado Pago. Nenhum valor é cobrado.
      </Alert>
      <SimulatedPayment orderId={order.id} />
    </Card>
  );
}

export default function PagarSimuladoPage({ params }: PageProps<"/creditos/pedidos/[id]/pagar-simulado">) {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader title="Pagamento" back={{ href: "/creditos", label: "Voltar para créditos" }} />
      <Suspense fallback={<Skeleton className="h-64 max-w-xl rounded-4" />}>
        <Simulated params={params} />
      </Suspense>
    </div>
  );
}
