import "server-only";

import { gatewayFetch } from "./gateway";

/**
 * Contrato de `POST /api/verify` (#28): pública, recebe só o hash e não revela dono nem
 * conteúdo da prova, apenas se ela existe, quando foi registrada e de que tipo é.
 */
export type VerifyResult =
  | { found: false }
  | { found: true; registered_at: string; kind: "screenshot" | "video" | "html" | "manifest" };

export type VerifyOutcome =
  | { ok: true; result: VerifyResult }
  | { ok: false; message: string };

export async function verifyEvidenceHash(sha256: string): Promise<VerifyOutcome> {
  const res = await gatewayFetch<VerifyResult>("/api/verify", {
    method: "POST",
    auth: false,
    body: { sha256 },
  });
  if (res.ok) return { ok: true, result: res.data };
  if (res.error.status === 429) {
    return { ok: false, message: res.error.message };
  }
  // 404 da rota (armazenamento ainda fora do ar), 5xx ou timeout: a página segue de pé (RNF02)
  return { ok: false, message: "A verificação está indisponível no momento. Tente novamente em instantes." };
}
