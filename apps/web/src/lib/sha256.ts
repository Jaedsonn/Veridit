/**
 * SHA-256 calculado no navegador (#32): na verificação pública o arquivo nunca sai do
 * computador da pessoa, só o hash é enviado. Usa a Web Crypto, presente no navegador
 * (em contexto seguro: https ou localhost) e no Node dos testes.
 */

export const SHA256_RE = /^[0-9a-f]{64}$/;

/** Mesmo limite do upload da verificação pública (#28). */
export const MAX_VERIFY_FILE_BYTES = 200 * 1024 * 1024;

export async function sha256Hex(data: ArrayBuffer | Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", data as BufferSource);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

/**
 * Aceita o hash como a pessoa colou: com espaços, quebras de linha, maiúsculas ou o
 * prefixo "sha256:" (como aparece em alguns laudos). Devolve o hex minúsculo ou null.
 */
export function normalizeSha256(input: string): string | null {
  const clean = input
    .trim()
    .replace(/^sha-?256\s*[:=]\s*/i, "")
    .replace(/\s+/g, "")
    .toLowerCase();
  return SHA256_RE.test(clean) ? clean : null;
}
