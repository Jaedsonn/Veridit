"use server";

import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import type { Capture } from "@/lib/captures";
import { isUuid } from "@/lib/evidences";
import { publicValues, type FormState } from "@/lib/form-state";
import { gatewayFetch } from "@/lib/gateway";
import { fieldErrorsOf, formValues } from "@/lib/validation/auth";
import { captureSchema } from "@/lib/validation/captures";

const KEY_RE = /^[A-Za-z0-9_-]{8,80}$/;

/** Campos da API (snake_case) para os do formulário. */
const API_FIELDS: Record<string, string> = { duration_seconds: "duration" };

/**
 * Pede a captura (REQ08): debita a carteira do contexto ativo e enfileira. A `Idempotency-Key`
 * nasce com o formulário, então um clique duplo devolve a mesma captura (#29).
 */
export async function createCaptureAction(_prev: FormState, form: FormData): Promise<FormState> {
  const values = formValues(form);
  const key = values.idempotencyKey ?? "";
  const parsed = captureSchema.safeParse(values);
  if (!parsed.success || !KEY_RE.test(key)) {
    return {
      status: "error",
      fieldErrors: parsed.success ? undefined : fieldErrorsOf(parsed.error),
      message: parsed.success ? "Não foi possível enviar o pedido. Recarregue a página." : undefined,
      values: publicValues(values),
    };
  }

  const { title, url, type, device, notes, durationSeconds } = parsed.data;
  const res = await gatewayFetch<Capture>("/api/captures", {
    method: "POST",
    body: { title, url, type, device, notes, duration_seconds: durationSeconds },
    headers: { "Idempotency-Key": key },
  });

  if (!res.ok) {
    const { error } = res;
    if (error.status === 401) redirect("/sessao/expirada");
    const fieldErrors: Record<string, string> = {};
    for (const [field, msg] of Object.entries(error.fieldErrors)) {
      fieldErrors[API_FIELDS[field] ?? field] = msg;
    }
    // `blocked_url` é sobre o endereço digitado; `insufficient_credits` volta como mensagem.
    if (error.code === "blocked_url") fieldErrors.url = error.message;
    return {
      status: "error",
      message: Object.keys(fieldErrors).length ? undefined : error.message,
      fieldErrors,
      values: publicValues(values),
      // Recusa definitiva: a próxima tentativa, com outros dados, usa outra chave.
      meta: error.status >= 400 && error.status < 500 ? { idempotencyKey: crypto.randomUUID() } : undefined,
    };
  }

  // O débito mudou o saldo no menu, no painel e no extrato.
  revalidatePath("/", "layout");
  redirect(`/capturas/${res.data.id}`);
}

export type CapturePoll = { ok: true; capture: Capture } | { ok: false; message: string };

/** Polling do acompanhamento (a cada 2 s, #32). */
export async function pollCaptureAction(captureId: string): Promise<CapturePoll> {
  if (!isUuid(captureId)) return { ok: false, message: "Captura não encontrada." };
  const res = await gatewayFetch<Capture>(`/api/captures/${captureId}`);
  if (res.ok) return { ok: true, capture: res.data };
  if (res.error.status === 401) redirect("/sessao/expirada");
  return { ok: false, message: res.error.message };
}
