import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Suspense } from "react";

import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { getBalance, getOrder } from "@/lib/credits";

import { OrderPanel } from "./order-panel";

export const metadata: Metadata = { title: "Pagamento · Veriditi" };

async function Order({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [order, balance] = await Promise.all([getOrder(id), getBalance()]);
  if (!order) notFound();
  return <OrderPanel initialOrder={order} initialBalance={balance} />;
}

export default function PedidoPage({ params }: PageProps<"/creditos/pedidos/[id]">) {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader title="Pagamento" back={{ href: "/creditos", label: "Voltar para créditos" }} />
      <Suspense
        fallback={
          <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
            <Spinner label="Carregando pedido" className="sr-only" />
            <Skeleton className="h-[28rem] rounded-4" />
            <Skeleton className="h-80 rounded-4" />
          </div>
        }
      >
        <Order params={params} />
      </Suspense>
    </div>
  );
}
