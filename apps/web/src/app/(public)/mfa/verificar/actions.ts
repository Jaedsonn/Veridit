"use server";

import { redirect } from "next/navigation";

import type { FormState } from "@/lib/form-state";
import { gatewayFetch } from "@/lib/gateway";
import { clearMfaChallenge, getMfaChallenge } from "@/lib/mfa";
import { attemptsMessage, isChallengeOver } from "@/lib/mfa-challenge";
import { setSession } from "@/lib/session";
import type { TokenPair } from "@/lib/tokens";
import { fieldErrorsOf, formValues, mfaVerifySchema } from "@/lib/validation/auth";

async function verifyChallenge() {
  const challenge = await getMfaChallenge();
  if (challenge?.kind !== "verify") redirect("/entrar?mfa=expirado");
  return challenge;
}

async function endChallenge(): Promise<never> {
  await clearMfaChallenge();
  redirect("/entrar?mfa=expirado");
}

export async function verifyMfaAction(_prev: FormState, form: FormData): Promise<FormState> {
  const values = formValues(form);
  const parsed = mfaVerifySchema.safeParse(values);
  if (!parsed.success) {
    return { status: "error", fieldErrors: fieldErrorsOf(parsed.error), meta: { method: values.method } };
  }

  const challenge = await verifyChallenge();
  const res = await gatewayFetch<TokenPair>("/api/auth/mfa/verify", {
    method: "POST",
    auth: false,
    body: { mfa_token: challenge.token, ...parsed.data },
  });

  if (!res.ok) {
    const { error } = res;
    if (isChallengeOver(error.code)) await endChallenge();
    const message = error.code === "invalid_mfa_code" ? attemptsMessage(error.extra.attempts_remaining) : error.message;
    return { status: "error", message, meta: { method: parsed.data.method } };
  }

  await setSession(res.data);
  await clearMfaChallenge();
  redirect(challenge.next);
}

export async function sendEmailCodeAction(): Promise<FormState> {
  const challenge = await verifyChallenge();
  const res = await gatewayFetch("/api/auth/mfa/email/send", {
    method: "POST",
    auth: false,
    body: { mfa_token: challenge.token },
  });
  if (!res.ok) {
    if (isChallengeOver(res.error.code)) await endChallenge();
    const wait = res.error.retryAfter;
    return { status: "error", message: wait ? `Aguarde ${wait} s para pedir outro código.` : res.error.message };
  }
  return { status: "success", message: "Enviamos um código de 6 dígitos para o seu e-mail. Ele vale por 15 minutos." };
}
