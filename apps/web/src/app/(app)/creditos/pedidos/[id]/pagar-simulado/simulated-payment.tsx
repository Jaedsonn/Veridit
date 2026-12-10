"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

import { simulatePaymentAction } from "../../../actions";

export function SimulatedPayment({ orderId }: { orderId: string }) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [pending, start] = useTransition();

  function confirm() {
    setError(null);
    start(async () => {
      const res = await simulatePaymentAction(orderId);
      if (!res.ok) {
        setError(res.message);
        return;
      }
      router.push(`/creditos/pedidos/${orderId}`);
    });
  }

  return (
    <div className="flex flex-col gap-3">
      {error && <Alert tone="error">{error}</Alert>}
      <Button onClick={confirm} pending={pending} pendingLabel="Confirmando" fullWidth>
        Confirmar pagamento simulado
      </Button>
    </div>
  );
}
