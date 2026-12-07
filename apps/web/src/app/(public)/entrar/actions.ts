"use server";

import { redirect } from "next/navigation";

import { publicValues, type FormState } from "@/lib/form-state";
import { gatewayFetch } from "@/lib/gateway";
import { setMfaChallenge } from "@/lib/mfa";
import { classifyLogin } from "@/lib/mfa-challenge";
import { safeNext } from "@/lib/safe-redirect";
import { setSession } from "@/lib/session";
import { fieldErrorsOf, formValues, loginSchema } from "@/lib/validation/auth";

export async function loginAction(_prev: FormState, form: FormData): Promise<FormState> {
  const values = formValues(form);
  const parsed = loginSchema.safeParse(values);
  if (!parsed.success) {
    return { status: "error", fieldErrors: fieldErrorsOf(parsed.error), values: publicValues(values) };
  }

  const res = await gatewayFetch("/api/auth/login", {
    method: "POST",
    auth: false,
    body: parsed.data,
  });

  if (!res.ok) {
    const { error } = res;
    if (error.status === 403 && error.code === "email_not_verified") {
      redirect(`/verificar-email?email=${encodeURIComponent(parsed.data.email)}`);
    }
    let message = error.message;
    if (error.status === 401) message = "E-mail ou senha incorretos.";
    if (error.status === 429) {
      message = error.retryAfter
        ? `Muitas tentativas, tente em ${error.retryAfter} s.`
        : "Muitas tentativas, tente novamente em instantes.";
    }
    return { status: "error", message, values: publicValues(values) };
  }

  const outcome = classifyLogin(res.data);
  if (!outcome) {
    return { status: "error", message: "Não foi possível entrar. Tente novamente.", values: publicValues(values) };
  }
  const next = safeNext(values.next);
  if (outcome.type === "mfa") {
    // Senha certa, mas a sessão só sai depois do 2º fator (#18)
    await setMfaChallenge({ token: outcome.token, kind: outcome.kind, next });
    redirect(outcome.kind === "setup" ? "/mfa/configurar" : "/mfa/verificar");
  }
  await setSession(outcome.tokens);
  redirect(next);
}
