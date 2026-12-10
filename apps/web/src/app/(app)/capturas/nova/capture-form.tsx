"use client";

import Link from "next/link";
import { useActionState, useState } from "react";

import { useClientValidation } from "@/components/forms/use-client-validation";
import { Alert } from "@/components/ui/alert";
import { Button, buttonClasses } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { RadioGroup } from "@/components/ui/radio-group";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { captureLabel, type CapturePrices, type CaptureType } from "@/lib/evidence";
import { initialFormState } from "@/lib/form-state";
import { creditsLabel } from "@/lib/money";
import { captureSchema } from "@/lib/validation/capture";

import { createCaptureAction } from "../actions";

export function CaptureForm({ balance, prices, idempotencyKey }: {
  balance: number | null;
  prices: CapturePrices;
  idempotencyKey: string;
}) {
  const [state, submit, pending] = useActionState(createCaptureAction, initialFormState);
  const [type, setType] = useState<CaptureType>("screenshot");
  const { errors, onSubmit } = useClientValidation(captureSchema, state.fieldErrors);
  const values = state.values ?? {};
  const insufficient = balance !== null && balance < prices[type];
  const key = typeof state.meta?.idempotencyKey === "string" ? state.meta.idempotencyKey : idempotencyKey;

  return (
    <form action={submit} onSubmit={onSubmit} noValidate className="flex flex-col gap-5">
      <input type="hidden" name="idempotencyKey" value={key} />
      {state.message && <Alert tone="error">{state.message}</Alert>}
      <FormField id="title" label="Título do registro" required error={errors.title}>
        <Input name="title" defaultValue={values.title} maxLength={120} />
      </FormField>
      <FormField id="url" label="Endereço do site" required error={errors.url}>
        <Input name="url" type="url" defaultValue={values.url} maxLength={2048} placeholder="https://exemplo.com.br" />
      </FormField>
      <FormField id="type" label="Tipo de registro" group required error={errors.type}>
        <RadioGroup
          name="type" value={type} columns={2} onValueChange={(value) => setType(value as CaptureType)}
          options={(["screenshot", "video"] as const).map((value) => ({
            value, label: captureLabel[value], description: creditsLabel(prices[value]),
          }))}
        />
      </FormField>
      <div className="grid gap-4 sm:grid-cols-2">
        <FormField id="device" label="Tela" error={errors.device}>
          <Select name="device" defaultValue={values.device ?? "desktop"}>
            <option value="desktop">Computador</option>
            <option value="mobile">Celular</option>
          </Select>
        </FormField>
        {type === "video" && (
          <FormField id="duration" label="Duração em segundos" required error={errors.duration}>
            <Input name="duration" type="number" min={10} max={60} defaultValue={values.duration ?? "30"} />
          </FormField>
        )}
      </div>
      <FormField id="notes" label="Observações (opcional)" error={errors.notes}>
        <Textarea name="notes" rows={3} maxLength={500} defaultValue={values.notes} />
      </FormField>
      <p className="text-body-sm" aria-live="polite">
        Custo de {creditsLabel(prices[type])} · {balance === null ? "Saldo indisponível" : `Saldo de ${creditsLabel(balance)}`}
      </p>
      {insufficient || state.meta?.insufficient ? (
        <Link href="/creditos" className={buttonClasses("secondary")}>Consultar créditos</Link>
      ) : null}
      <Button type="submit" disabled={insufficient} pending={pending} pendingLabel="Iniciando registro">
        Iniciar registro
      </Button>
    </form>
  );
}
