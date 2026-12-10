import Link from "next/link";
import { Suspense } from "react";

import { Alert } from "@/components/ui/alert";
import { buttonClasses } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { Spinner } from "@/components/ui/spinner";
import { getBalance } from "@/lib/credits";
import { getCapturePrices } from "@/lib/evidence-api";

import { CaptureForm } from "./capture-form";

async function NewCapture() {
  const [balance, prices] = await Promise.all([getBalance(), getCapturePrices()]);
  if (!prices) return <Alert tone="warning">Não foi possível consultar o custo do registro. Tente novamente em instantes.</Alert>;
  return <CaptureForm balance={balance} prices={prices} idempotencyKey={crypto.randomUUID()} />;
}

export default function NovaCapturaPage() {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Novo registro"
        back={{ href: "/provas", label: "Minhas provas" }}
        actions={<Link href="/capturas/interativa" className={buttonClasses("secondary")}>Captura interativa</Link>}
      />
      <Card className="w-full max-w-3xl">
        <Suspense fallback={<Spinner label="Carregando formulário de registro" />}>
          <NewCapture />
        </Suspense>
      </Card>
    </div>
  );
}
