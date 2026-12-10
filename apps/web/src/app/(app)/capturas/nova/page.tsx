import type { Metadata } from "next";
import { Suspense } from "react";

import { Card, CardHeader } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { getPrices } from "@/lib/captures";
import { getBalance } from "@/lib/credits";

import { CaptureForm } from "./capture-form";

export const metadata: Metadata = { title: "Nova captura · Veriditi" };

async function CaptureFormSection() {
  const [prices, balance] = await Promise.all([getPrices(), getBalance()]);
  return <CaptureForm idempotencyKey={crypto.randomUUID()} prices={prices} balance={balance} />;
}

export default function NovaCapturaPage() {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader
        title="Nova captura"
        description="Registre uma ocorrência: o Veriditi captura o site, calcula o hash SHA-256 e guarda a prova."
        back={{ href: "/provas", label: "Voltar para minhas provas" }}
      />
      <Card aria-labelledby="captura-title" className="flex max-w-2xl flex-col gap-6">
        <CardHeader titleId="captura-title" title="Dados do registro" divider />
        <Suspense fallback={<Skeleton className="h-96 rounded-3" />}>
          <CaptureFormSection />
        </Suspense>
      </Card>
    </div>
  );
}
