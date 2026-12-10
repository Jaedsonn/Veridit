"use client";

import Link from "next/link";
import { useActionState, useState } from "react";

import { useClientValidation } from "@/components/forms/use-client-validation";
import { Alert } from "@/components/ui/alert";
import { Button, buttonClasses } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { RadioGroup } from "@/components/ui/radio-group";
import { Textarea } from "@/components/ui/textarea";
import type { CapturePrices, CaptureType } from "@/lib/captures";
import { initialFormState } from "@/lib/form-state";
import { creditsLabel } from "@/lib/money";
import { DEFAULT_VIDEO_SECONDS, MAX_VIDEO_SECONDS, MIN_VIDEO_SECONDS, captureSchema } from "@/lib/validation/captures";

import { createCaptureAction } from "../actions";

type Props = { idempotencyKey: string; prices: CapturePrices | null; balance: number | null };

export function CaptureForm({ idempotencyKey, prices, balance }: Props) {
  const [state, formAction, pending] = useActionState(createCaptureAction, initialFormState);
  const { errors, onSubmit } = useClientValidation(captureSchema, state.fieldErrors);
  const v = state.values ?? {};
  const [type, setType] = useState<CaptureType>(v.type === "video" ? "video" : "screenshot");
  // Chave nova só depois de uma recusa definitiva do servidor
  const key = typeof state.meta?.idempotencyKey === "string" ? state.meta.idempotencyKey : idempotencyKey;

  const cost = prices?.[type] ?? null;
  const insufficient = cost !== null && balance !== null && balance < cost;

  return (
    <form action={formAction} onSubmit={onSubmit} noValidate className="flex flex-col gap-6">
      {state.message && <Alert tone="error">{state.message}</Alert>}
      <input type="hidden" name="idempotencyKey" value={key} />

      <FormField id="title" label="Título do registro:" error={errors.title} required>
        <Input name="title" defaultValue={v.title} maxLength={120} autoComplete="off" />
      </FormField>

      <FormField
        id="url"
        label="Endereço do site:"
        error={errors.url}
        hint="Começa com http:// ou https://"
        required
      >
        <Input name="url" type="url" inputMode="url" defaultValue={v.url} maxLength={2048} placeholder="https://" />
      </FormField>

      <FormField id="type" group label="Tipo de captura:" error={errors.type} required>
        <RadioGroup
          name="type"
          columns={2}
          value={type}
          onValueChange={(t) => setType(t as CaptureType)}
          options={[
            {
              value: "screenshot",
              label: "Captura de tela",
              description: prices ? creditsLabel(prices.screenshot) : undefined,
            },
            { value: "video", label: "Vídeo", description: prices ? creditsLabel(prices.video) : undefined },
          ]}
        />
      </FormField>

      <FormField id="device" group label="Dispositivo:" error={errors.device} required>
        <RadioGroup
          name="device"
          columns={2}
          defaultValue={v.device === "mobile" ? "mobile" : "desktop"}
          options={[
            { value: "desktop", label: "Computador", description: "1366 × 768" },
            { value: "mobile", label: "Celular", description: "Emulação de tela de celular" },
          ]}
        />
      </FormField>

      {type === "video" && (
        <FormField
          id="duration"
          label="Duração do vídeo (segundos):"
          error={errors.duration}
          hint={`De ${MIN_VIDEO_SECONDS} a ${MAX_VIDEO_SECONDS}. Sem valor, ${DEFAULT_VIDEO_SECONDS}.`}
        >
          <Input
            name="duration"
            type="number"
            inputMode="numeric"
            min={MIN_VIDEO_SECONDS}
            max={MAX_VIDEO_SECONDS}
            defaultValue={v.duration}
            placeholder={String(DEFAULT_VIDEO_SECONDS)}
          />
        </FormField>
      )}

      <FormField id="notes" label="Observações (opcional):" error={errors.notes}>
        <Textarea name="notes" defaultValue={v.notes} maxLength={500} />
      </FormField>

      <div className="flex flex-col gap-3 rounded-3 bg-surface-container-2 px-5 py-4 text-sm">
        <p className="flex flex-wrap items-baseline justify-between gap-2">
          <span className="text-on-surface-2">Custo deste registro</span>
          <span className="font-bold tabular-nums">{cost === null ? "indisponível" : creditsLabel(cost)}</span>
        </p>
        <p className="flex flex-wrap items-baseline justify-between gap-2">
          <span className="text-on-surface-2">Saldo atual</span>
          <span className="font-bold tabular-nums">{balance === null ? "indisponível" : creditsLabel(balance)}</span>
        </p>
      </div>

      {insufficient && (
        <Alert tone="warning">
          Saldo insuficiente para este tipo de captura.{" "}
          <Link href="/creditos" className="font-bold underline">
            Comprar créditos
          </Link>
        </Alert>
      )}

      <div className="flex flex-wrap gap-3">
        <Button type="submit" pending={pending} disabled={insufficient}>
          Registrar ocorrência
        </Button>
        <Link href="/provas" className={buttonClasses("secondary")}>
          Cancelar
        </Link>
      </div>
    </form>
  );
}
