import { describe, expect, it } from "vitest";

import {
  attemptsMessage,
  classifyLogin,
  decodeChallenge,
  encodeChallenge,
  isChallengeOver,
  recoveryCodesText,
} from "./mfa-challenge";

describe("classifyLogin", () => {
  it("sessão direta", () => {
    const tokens = { access_token: "a", refresh_token: "r", expires_in: 900 };
    expect(classifyLogin(tokens)).toEqual({ type: "session", tokens });
  });

  it("1º acesso exige configurar", () => {
    expect(classifyLogin({ mfa_setup_required: true, mfa_token: "t" })).toEqual({
      type: "mfa",
      kind: "setup",
      token: "t",
      methods: ["totp"],
    });
  });

  it("MFA ativo pede o 2º fator e ignora métodos desconhecidos", () => {
    expect(classifyLogin({ mfa_required: true, mfa_token: "t", methods: ["totp", "sms", "email"] })).toEqual({
      type: "mfa",
      kind: "verify",
      token: "t",
      methods: ["totp", "email"],
    });
  });

  it("resposta estranha não vira sessão", () => {
    expect(classifyLogin(null)).toBeNull();
    expect(classifyLogin({ mfa_token: "t" })).toBeNull();
    expect(classifyLogin({ access_token: "a" })).toBeNull();
  });
});

describe("cookie do desafio", () => {
  it("ida e volta", () => {
    const c = { token: "jwt", kind: "verify" as const, next: "/creditos" };
    expect(decodeChallenge(encodeChallenge(c))).toEqual(c);
  });

  it("recusa conteúdo adulterado e corrige next externo", () => {
    expect(decodeChallenge(undefined)).toBeNull();
    expect(decodeChallenge("{")).toBeNull();
    expect(decodeChallenge(JSON.stringify({ token: "t", kind: "admin", next: "/" }))).toBeNull();
    expect(decodeChallenge(JSON.stringify({ token: "t", kind: "setup", next: "//evil.com" }))?.next).toBe("/painel");
  });
});

describe("mensagens", () => {
  it("tentativas restantes", () => {
    expect(attemptsMessage(4)).toBe("Código incorreto. Restam 4 tentativas.");
    expect(attemptsMessage(1)).toBe("Código incorreto. Resta 1 tentativa.");
    expect(attemptsMessage(undefined)).toBe("Código incorreto.");
  });

  it("desafio encerrado", () => {
    expect(isChallengeOver("mfa_locked")).toBe(true);
    expect(isChallengeOver("invalid_mfa_token")).toBe(true);
    expect(isChallengeOver("invalid_mfa_code")).toBe(false);
  });

  it("arquivo dos códigos de recuperação", () => {
    const text = recoveryCodesText(["AAAA-BBBB", "CCCC-DDDD"], new Date("2026-12-07T15:00:00Z"), "ana@exemplo.com");
    expect(text).toContain("Conta: ana@exemplo.com");
    expect(text).toContain("Gerados em: 07/12/2026, 12:00");
    expect(text.trim().split("\n").slice(-2)).toEqual(["AAAA-BBBB", "CCCC-DDDD"]);
    expect(recoveryCodesText(["AAAA-BBBB"], new Date())).not.toContain("Conta:");
  });
});
