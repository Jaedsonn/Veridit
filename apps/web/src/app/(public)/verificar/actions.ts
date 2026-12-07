"use server";

import { normalizeSha256 } from "@/lib/sha256";
import { verifyEvidenceHash, type VerifyResult } from "@/lib/verify";

export type VerifyState =
  | { status: "idle" }
  | { status: "invalid"; message: string }
  | { status: "error"; message: string }
  | { status: "done"; sha256: string; result: VerifyResult };

/** O cliente já calculou ou normalizou o hash; o servidor confere de novo (o cliente nunca é confiável). */
export async function verifyAction(_prev: VerifyState, form: FormData): Promise<VerifyState> {
  const raw = form.get("sha256");
  const sha256 = typeof raw === "string" ? normalizeSha256(raw) : null;
  if (!sha256) {
    return { status: "invalid", message: "Informe um hash SHA-256 válido: 64 caracteres de 0 a 9 e de a a f." };
  }
  const outcome = await verifyEvidenceHash(sha256);
  if (!outcome.ok) return { status: "error", message: outcome.message };
  return { status: "done", sha256, result: outcome.result };
}
