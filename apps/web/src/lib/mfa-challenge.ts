/**
 * Desafio do segundo fator entre o login e as telas /mfa/* (#20).
 * O `mfa_token` (JWT de 5 min, aud="mfa") fica num cookie httpOnly, nunca na URL.
 * Sem `server-only`: as funções puras têm testes.
 */

import type { TokenPair } from "./tokens";

export const MFA_COOKIE = "vrd_mfa";
/** Mesma validade do `mfa_token` no auth. */
export const MFA_MAX_AGE_S = 300;

export type MfaKind = "setup" | "verify";
export type MfaMethod = "totp" | "email" | "recovery_code";

export type MfaChallenge = {
  token: string;
  /** setup: 1º acesso, configurar o app. verify: provar o 2º fator. */
  kind: MfaKind;
  /** Para onde ir depois (já validado por safeNext). */
  next: string;
};

/** Respostas do `POST /api/auth/login` (#18). */
export type LoginOutcome =
  | { type: "session"; tokens: TokenPair }
  | { type: "mfa"; kind: MfaKind; token: string; methods: MfaMethod[] };

const METHODS: readonly MfaMethod[] = ["totp", "email", "recovery_code"];

export function classifyLogin(data: unknown): LoginOutcome | null {
  const d = data as Record<string, unknown> | null;
  if (!d || typeof d !== "object") return null;
  if (typeof d.mfa_token === "string" && d.mfa_token) {
    if (d.mfa_setup_required === true) return { type: "mfa", kind: "setup", token: d.mfa_token, methods: ["totp"] };
    if (d.mfa_required === true) {
      const methods = Array.isArray(d.methods) ? d.methods.filter((m): m is MfaMethod => METHODS.includes(m)) : [];
      return { type: "mfa", kind: "verify", token: d.mfa_token, methods: methods.length ? methods : ["totp"] };
    }
    return null;
  }
  if (typeof d.access_token === "string" && typeof d.refresh_token === "string" && typeof d.expires_in === "number") {
    return { type: "session", tokens: d as unknown as TokenPair };
  }
  return null;
}

export function encodeChallenge(challenge: MfaChallenge): string {
  return JSON.stringify(challenge);
}

export function decodeChallenge(raw: string | undefined): MfaChallenge | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as Partial<MfaChallenge>;
    if (typeof v.token !== "string" || !v.token) return null;
    if (v.kind !== "setup" && v.kind !== "verify") return null;
    const next = typeof v.next === "string" && v.next.startsWith("/") && !v.next.startsWith("//") ? v.next : "/painel";
    return { token: v.token, kind: v.kind, next };
  } catch {
    return null;
  }
}

/** O desafio acabou: token expirado, já usado ou travado pelas 5 falhas. Volta ao login. */
export function isChallengeOver(code: string | undefined): boolean {
  return code === "invalid_mfa_token" || code === "mfa_locked";
}

export function attemptsMessage(remaining: unknown): string {
  if (typeof remaining !== "number") return "Código incorreto.";
  if (remaining <= 0) return "Código incorreto.";
  return `Código incorreto. ${remaining === 1 ? "Resta 1 tentativa" : `Restam ${remaining} tentativas`}.`;
}

/** Conteúdo do .txt dos códigos de recuperação. */
export function recoveryCodesText(codes: readonly string[], generatedAt: Date, email?: string): string {
  const when = new Intl.DateTimeFormat("pt-BR", {
    dateStyle: "short",
    timeStyle: "short",
    timeZone: "America/Sao_Paulo",
  }).format(generatedAt);
  return [
    "Veriditi: códigos de recuperação da verificação em duas etapas",
    ...(email ? [`Conta: ${email}`] : []),
    `Gerados em: ${when}`,
    "",
    "Cada código funciona uma única vez. Use quando estiver sem o app autenticador.",
    "Guarde este arquivo em um lugar seguro e não o compartilhe.",
    "",
    ...codes,
    "",
  ].join("\n");
}
