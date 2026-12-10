"use client";

import Link from "next/link";
import { useEffect, useState, useTransition } from "react";

import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button, buttonClasses } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { CheckIcon, ClockIcon, CoinsIcon, CopyIcon } from "@/components/ui/icons";
import { ResultState } from "@/components/ui/result-state";
import { Textarea } from "@/components/ui/textarea";
import { safeCheckoutRedirect } from "@/lib/checkout-url";
import type { Order } from "@/lib/credits";
import { creditsLabel, formatBRL } from "@/lib/money";

import { pollOrderAction, simulatePaymentAction } from "../../actions";
import { PurchaseStepper } from "../../purchase-stepper";

const POLL_MS = 3000;

function remaining(expiresAt: string, now: number): string {
  const seconds = Math.max(0, Math.floor((Date.parse(expiresAt) - now) / 1000));
  return `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}


/** Resumo do pedido, igual em todos os estados. */
function OrderSummary({ order }: { order: Order }) {
  return (
    <dl className="flex flex-col gap-3 text-sm">
      <div className="flex justify-between gap-3">
        <dt className="text-on-surface-2">Pacote</dt>
        <dd className="font-bold">{order.package.name}</dd>
      </div>
      <div className="flex justify-between gap-3">
        <dt className="text-on-surface-2">Créditos</dt>
        <dd className="font-bold">{creditsLabel(order.credits)}</dd>
      </div>
      <div className="flex items-baseline justify-between gap-3 border-t border-border-1 pt-3">
        <dt className="font-bold">Total</dt>
        <dd className="text-section-title tabular-nums">{formatBRL(order.amount_cents)}</dd>
      </div>
    </dl>
  );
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

  if (order.status === "paid") {
    return (
      <>
        <PurchaseStepper current={4} />
        <Card className="mx-auto flex w-full max-w-2xl flex-col gap-6">
          <ResultState
            tone="success"
            title="Pagamento confirmado!"
            actions={
              <>
                <Link href="/painel" className={buttonClasses("primary")}>
                  Ir para o painel
                </Link>
                <Link href="/creditos/extrato" className={buttonClasses("secondary")}>
                  Ver extrato
                </Link>
              </>
            }
          >
            <p role="status">{creditsLabel(order.credits)} foram adicionados à sua carteira.</p>
          </ResultState>
          <div className="rounded-3 bg-surface-container-2 p-4 sm:p-5">
            <OrderSummary order={order} />
          </div>
          <p className="text-center font-bold" aria-live="polite">
            Saldo atual: {balance === null ? "indisponível" : creditsLabel(balance)}
          </p>
        </Card>
      </>
    );
  }

  if (order.status !== "pending") {
    const expired = order.status === "expired";
    const viaMercadoPago = order.payment_method === "mercadopago";
    return (
      <>
        <PurchaseStepper current={3} />
        <Card className="mx-auto flex w-full max-w-2xl flex-col gap-6">
          <ResultState
            tone={expired ? "warning" : "error"}
            icon={expired ? <ClockIcon /> : undefined}
            title={expired ? (viaMercadoPago ? "Este pagamento expirou" : "Este PIX expirou") : "Não foi possível iniciar o pagamento"}
            actions={
              <>
                <Link href={`/creditos/comprar/${order.package.code}`} className={buttonClasses("primary")}>
                  {viaMercadoPago ? "Fazer novo pedido" : "Gerar novo PIX"}
                </Link>
                <Link href="/creditos" className={buttonClasses("secondary")}>
                  Ver pacotes
                </Link>
              </>
            }
          >
            <p role="alert">
              {expired ? "O prazo de pagamento terminou e nada foi cobrado." : "Nada foi cobrado. Tente de novo."}
            </p>
          </ResultState>
          <div className="rounded-3 bg-surface-container-2 p-4 sm:p-5">
            <OrderSummary order={order} />
          </div>
        </Card>
      </>
    );
  }

  if (order.payment_method === "mercadopago") {
    const checkoutTarget = safeCheckoutRedirect(order.checkout_url);
    return (
      <>
        <PurchaseStepper current={3} />
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
          <Card aria-labelledby="mp-title" className="flex flex-col gap-6">
            <CardHeader
              titleId="mp-title"
              title="Aguardando a confirmação do Mercado Pago"
              description="Conclua o pagamento no Mercado Pago. Esta tela atualiza sozinha quando ele confirmar."
              divider
            />
            <div className="flex flex-wrap items-center gap-3" aria-live="polite">
              <Badge variant="warning">
                <span aria-hidden="true" className="mr-1.5 size-2 rounded-full bg-warning motion-safe:animate-pulse" />
                Aguardando pagamento
              </Badge>
              <span className="text-body-sm">Pedido válido até {new Date(order.expires_at).toLocaleString("pt-BR")}.</span>
            </div>
            {checkoutTarget ? (
              <a href={checkoutTarget} className={buttonClasses("primary")}>
                Ir para o Mercado Pago
              </a>
            ) : (
              <Alert tone="warning">Não foi possível abrir o Mercado Pago. Faça um novo pedido.</Alert>
            )}
            {error && <Alert tone="error">{error}</Alert>}
          </Card>
          <aside aria-labelledby="resumo-title" className="flex flex-col gap-6 lg:sticky lg:top-24">
            <Card className="flex flex-col gap-5">
              <CardHeader titleId="resumo-title" title="Resumo do pedido" icon={<CoinsIcon />} />
              <OrderSummary order={order} />
            </Card>
          </aside>
        </div>
      </>
    );
  }

  return (
    <>
      <PurchaseStepper current={3} />
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <Card aria-labelledby="pix-title" className="flex flex-col gap-6">
          <CardHeader
            titleId="pix-title"
            title="Pague com PIX"
            description="Abra o app do seu banco e escaneie o QR Code ou cole o código PIX."
            divider
          />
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
                className="size-52 shrink-0 rounded-3 border border-border-1 bg-surface-container-1 p-2 shadow-1"
              />
            )}
            <div className="flex w-full min-w-0 flex-col gap-3">
              <FormField id="pix-code" label="PIX copia e cola:">
                <Textarea
                  readOnly
                  mono
                  rows={4}
                  value={order.pix_copy_paste ?? ""}
                  className="resize-none break-all bg-surface-container-2"
                  onFocus={(e) => e.currentTarget.select()}
                />
              </FormField>
              <div className="flex flex-wrap items-center gap-3">
                <Button variant="secondary" onClick={copy}>
                  {copied ? <CheckIcon className="size-4 text-success" /> : <CopyIcon className="size-4" />}
                  {copied ? "Copiado!" : "Copiar código PIX"}
                </Button>
                <span className="sr-only" aria-live="polite">
                  {copied ? "Código PIX copiado." : ""}
                </span>
                <p className="inline-flex items-center gap-1.5 text-body-sm">
                  <ClockIcon className="size-4" />
                  Expira em <span className="font-mono font-bold text-on-surface-1">{remaining(order.expires_at, now)}</span>
                </p>
              </div>
            </div>
          </div>
        </Card>

        <aside aria-labelledby="resumo-title" className="flex flex-col gap-6 lg:sticky lg:top-24">
          <Card className="flex flex-col gap-5">
            <CardHeader titleId="resumo-title" title="Resumo do pedido" icon={<CoinsIcon />} />
            <OrderSummary order={order} />
            <div className="flex flex-col gap-2 rounded-3 bg-surface-container-2 p-4">
              <Badge variant="warning" className="self-start">
                <span aria-hidden="true" className="mr-1.5 size-2 rounded-full bg-warning motion-safe:animate-pulse" />
                Aguardando pagamento
              </Badge>
              <p className="text-body-sm" aria-live="polite">
                Aguardando o pagamento. Esta tela atualiza sozinha.
              </p>
            </div>
            {order.provider === "sandbox" && (
              <Button onClick={simulate} pending={paying} pendingLabel="Simulando pagamento" fullWidth>
                Simular pagamento
              </Button>
            )}
          </Card>
        </aside>
      </div>
    </>
  );
}
