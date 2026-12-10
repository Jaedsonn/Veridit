import { Suspense } from "react";

import { Alert } from "@/components/ui/alert";
import { PageHeader } from "@/components/ui/page-header";
import { Spinner } from "@/components/ui/spinner";
import { getBalance } from "@/lib/credits";
import { getCapturePrices } from "@/lib/evidence-api";
import { getCurrentUser, tenantName } from "@/lib/user";

import { InteractiveCapture } from "./interactive-capture";

async function CaptureContent() {
  const [balance, prices, user] = await Promise.all([getBalance(), getCapturePrices(), getCurrentUser()]);
  if (!prices) return <Alert tone="warning">Não foi possível consultar o custo do registro. Tente novamente em instantes.</Alert>;
  return <InteractiveCapture
    key={`${user.id}:${user.active_tenant.id}`}
    actorId={String(user.id)}
    tenantId={String(user.active_tenant.id)}
    tenantName={tenantName(user)}
    balance={balance}
    prices={prices}
  />;
}

export default function InteractivePage() {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Captura interativa"
        description="Navegue no site e escolha o que registrar."
        back={{ href: "/capturas/nova", label: "Novo registro" }}
      />
      <Suspense fallback={<Spinner label="Carregando captura interativa" />}>
        <CaptureContent />
      </Suspense>
    </div>
  );
}
