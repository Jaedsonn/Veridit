"use server";

import { redirect } from "next/navigation";

import type { FormState } from "@/lib/form-state";
import { gatewayFetch } from "@/lib/gateway";
import { clearMfaChallenge, getMfaChallenge, qrCodeDataUri } from "@/lib/mfa";
import { attemptsMessage, isChallengeOver } from "@/lib/mfa-challenge";
import { setSession } from "@/lib/session";
import type { TokenPair } from "@/lib/tokens";
import { fieldErrorsOf, formValues, mfaConfirmSchema } from "@/lib/validation/auth";

type TotpSetup = { secret: string; otpauth_uri: string };
type Enabled = TokenPair & { recovery_codes: string[] };

/**
 * O setup tem dois caminhos com o mesmo resultado:
 * - 1º acesso: o cookie do desafio (`mfa_token` de setup) autentica as chamadas;
 * - sessão aberta sem MFA (o auth estava com MFA_ENFORCED=false): o JWT da sessão.
 */
async function challengeOrSession() {
  const challenge = await getMfaChallenge();
  return challenge?.kind === "setup" ? challenge : null;
}

async function endChallenge(): Promise<never> {
  await clearMfaChallenge();
  redirect("/entrar?mfa=expirado");
}

export async function startSetupAction(): Promise<FormState> {
  const challenge = await challengeOrSession();
  const res = challenge
    ? await gatewayFetch<TotpSetup>("/api/auth/mfa/totp/setup", {
        method: "POST",
        auth: false,
        body: { mfa_token: challenge.token },
      })
    : await gatewayFetch<TotpSetup>("/api/me/mfa/totp/setup", { method: "POST" });

  if (!res.ok) {
    if (challenge && isChallengeOver(res.error.code)) await endChallenge();
    if (res.error.code === "mfa_already_enabled") redirect("/painel");
    if (!challenge && res.error.status === 401) redirect("/sessao/expirada");
    return { status: "error", message: res.error.message };
  }

  return {
    status: "success",
    meta: { secret: res.data.secret, qr: await qrCodeDataUri(res.data.otpauth_uri) },
  };
}

export async function confirmSetupAction(_prev: FormState, form: FormData): Promise<FormState> {
  const parsed = mfaConfirmSchema.safeParse(formValues(form));
  if (!parsed.success) return { status: "error", fieldErrors: fieldErrorsOf(parsed.error) };

  const challenge = await challengeOrSession();
  const res = challenge
    ? await gatewayFetch<Enabled>("/api/auth/mfa/totp/confirm", {
        method: "POST",
        auth: false,
        body: { mfa_token: challenge.token, code: parsed.data.code },
      })
    : await gatewayFetch<Enabled>("/api/me/mfa/totp/confirm", { method: "POST", body: parsed.data });

  if (!res.ok) {
    const { error } = res;
    if (challenge && isChallengeOver(error.code)) await endChallenge();
    if (error.code === "invalid_mfa_code") {
      return { status: "error", message: attemptsMessage(error.extra.attempts_remaining) };
    }
    if (!challenge && error.status === 401) redirect("/sessao/expirada");
    return { status: "error", message: error.message };
  }

  if (challenge) {
    // 1º acesso: a sessão nasce aqui. Os códigos aparecem antes de seguir para o painel
    await setSession(res.data);
    await clearMfaChallenge();
  }
  return {
    status: "success",
    meta: { recoveryCodes: res.data.recovery_codes, next: challenge?.next ?? "/painel" },
  };
}
