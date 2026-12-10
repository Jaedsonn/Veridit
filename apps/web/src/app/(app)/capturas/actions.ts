"use server";

import { redirect } from "next/navigation";

import { UUID, type Capture } from "@/lib/evidence";
import { publicValues, type FormState } from "@/lib/form-state";
import { gatewayFetch } from "@/lib/gateway";
import { fieldErrorsOf, formValues } from "@/lib/validation/auth";
import { captureSchema } from "@/lib/validation/capture";

export async function createCaptureAction(_previous: FormState, form: FormData): Promise<FormState> {
  const values = formValues(form);
  const parsed = captureSchema.safeParse(values);
  if (!parsed.success) {
    return { status: "error", fieldErrors: fieldErrorsOf(parsed.error), values: publicValues(values) };
  }
  if (!UUID.test(values.idempotencyKey ?? "")) {
    return { status: "error", message: "Recarregue a página para iniciar o registro." };
  }

  const { duration, ...payload } = parsed.data;
  const result = await gatewayFetch<Capture>("/api/captures", {
    method: "POST",
    body: { ...payload, ...(payload.type === "video" ? { duration_seconds: Number(duration) } : {}) },
    headers: { "Idempotency-Key": values.idempotencyKey },
  });

  if (result.ok) redirect(`/capturas/${result.data.id}`);
  if (result.error.status === 401) redirect("/sessao/expirada");
  return {
    status: "error",
    message: result.error.message,
    fieldErrors: result.error.fieldErrors,
    values: publicValues(values),
    meta: {
      insufficient: result.error.status === 402,
      ...(result.error.code === "idempotency_key_reused" ? { idempotencyKey: crypto.randomUUID() } : {}),
    },
  };
}

export async function readCapture(id: string) {
  if (!UUID.test(id)) return null;
  const result = await gatewayFetch<Capture>(`/api/captures/${id}`);
  if (!result.ok && result.error.status === 401) redirect("/sessao/expirada");
  return result;
}
