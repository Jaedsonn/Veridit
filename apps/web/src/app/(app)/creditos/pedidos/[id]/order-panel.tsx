"use client";

import Link from "next/link";
import { useEffect, useState, useTransition } from "react";

import { Alert } from "@/components/ui/alert";
import { Button, buttonClasses } from "@/components/ui/button";
import { Card, CardTitle } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { Textarea } from "@/components/ui/textarea";
import type { Order } from "@/lib/credits";
import { creditsLabel, formatBRL } from "@/lib/money";

import { pollOrderAction, simulatePaymentAction } from "../../actions";
import { PurchaseStepper } from "../../purchase-stepper";

const POLL_MS = 3000;

function remaining(expiresAt: string, now: number): string {
  const seconds = Math.max(0, Math.floor((Date.parse(expiresAt) - now) / 1000));
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

export function OrderPanel({ initialOrder, initialBalance }: { initialOrder: Order; initialBalance: number | null }) {
  const [order, setOrder] = useState(initialOrder);
  const [balance, setBalance] = useState(initialBalance);
  const [now, setNow] = useState(() => Date.now());
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [paying, startPaying] = useTransition();
  const pending = order.status === "pending";

  // Relógio da validade e polling do status enquanto o PIX espera pagamento
  useEffect(() => {
    if (!pending) return;
    const tick = setInterval(() => setNow(Date.now()), 1000);
    const poll = setInterval(async () => {
      const res = await pollOrderAction(order.id);
      if (res.ok) setOrder(res.order);
    }, POLL_MS);
    return () => {
      clearInterval(tick);
      clearInterval(poll);
    };
  }, [pending, order.id]);

  async function copy() {
    if (!order.pix_copy_paste) return;
    try {
      await navigator.clipboard.writeText(order.pix_copy_paste);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      setError("Não foi possível copiar. Selecione o código e copie manualmente.");
    }
  }

  function simulate() {
    setError(null);
    startPaying(async () => {
      const res = await simulatePaymentAction(order.id);
      if (res.ok) {
        setOrder(res.order);
        setBalance(res.balance);
      } else {
        setError(res.message);
        const poll = await pollOrderAction(order.id);
        if (poll.ok) setOrder(poll.order);
      }
    });
  }

  const summary = (
    <p className="text-body-sm">
      Pacote <strong className="text-on-surface-1">{order.package.name}</strong> · {creditsLabel(order.credits)} ·{" "}
      <strong className="text-on-surface-1">{formatBRL(order.amount_cents)}</strong>
    </p>
  );

  if (order.status === "paid") {
    return (
      <>
        <PurchaseStepper current={4} />
        <Card className="flex flex-col gap-5">
          <Alert tone="success" title="Pagamento confirmado!">
            {creditsLabel(order.credits)} foram adicionados à sua carteira.
          </Alert>
          {summary}
          <p className="text-metric" aria-live="polite">
            Saldo atual: {balance === null ? "indisponível" : creditsLabel(balance)}
          </p>
          <div className="flex flex-wrap gap-3">
            <Link href="/painel" className={buttonClasses("primary")}>
              Ir para o painel
            </Link>
            <Link href="/creditos/extrato" className={buttonClasses("secondary")}>
              Ver extrato
            </Link>
          </div>
        </Card>
      </>
    );
  }

  if (order.status !== "pending") {
    const expired = order.status === "expired";
    return (
      <>
        <PurchaseStepper current={3} />
        <Card className="flex flex-col gap-5">
          <Alert tone="error" title={expired ? "Este PIX expirou." : "Não foi possível iniciar o pagamento."}>
            {expired ? "O prazo de pagamento terminou e nada foi cobrado." : "Nada foi cobrado. Tente de novo."}
          </Alert>
          {summary}
          <Link href={`/creditos/comprar/${order.package.code}`} className={buttonClasses("primary")}>
            Gerar novo PIX
          </Link>
        </Card>
      </>
    );
  }

  return (
    <>
      <PurchaseStepper current={3} />
      <Card className="flex flex-col gap-6">
        <div className="flex flex-col gap-1">
          <CardTitle>Pague com PIX</CardTitle>
          {summary}
        </div>
        {order.provider === "sandbox" && (
          <Alert tone="info" title="Ambiente de demonstração">
            O PIX é simulado e nenhum valor é cobrado. Use o botão &quot;Simular pagamento&quot; para confirmar.
          </Alert>
        )}
        {error && <Alert tone="error">{error}</Alert>}

        <div className="flex flex-col items-center gap-6 sm:flex-row sm:items-start">
          {order.pix_qr_svg && (
            // eslint-disable-next-line @next/next/no-img-element -- SVG gerado pelo serviço, em data URI
            <img
              src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(order.pix_qr_svg)}`}
              alt="QR Code do PIX"
              width={208}
              height={208}
              className="size-52 shrink-0 rounded-2 border border-border-1 bg-surface-container-1 p-2"
            />
          )}
          <div className="flex w-full min-w-0 flex-col gap-3">
            <FormField id="pix-code" label="PIX copia e cola:">
              <Textarea
                readOnly
                mono
                rows={4}
                value={order.pix_copy_paste ?? ""}
                className="resize-none break-all"
                onFocus={(e) => e.currentTarget.select()}
              />
            </FormField>
            <div className="flex flex-wrap items-center gap-3">
              <Button variant="secondary" onClick={copy}>
                {copied ? "Copiado!" : "Copiar código PIX"}
              </Button>
              <span className="sr-only" aria-live="polite">
                {copied ? "Código PIX copiado." : ""}
              </span>
              <p className="text-body-sm">
                Expira em <span className="font-mono font-bold">{remaining(order.expires_at, now)}</span>
              </p>
            </div>
          </div>
        </div>

        <p className="text-body-sm" aria-live="polite">
          Aguardando o pagamento. Esta tela atualiza sozinha.
        </p>
        {order.provider === "sandbox" && (
          <Button onClick={simulate} pending={paying} pendingLabel="Simulando pagamento" fullWidth>
            Simular pagamento
          </Button>
        )}
      </Card>
    </>
  );
}
