/**
 * CNPJ alfanumérico (IN RFB 2.229/2024) no navegador: mesma regra do value object `Cnpj`
 * do auth (#104, D-U9). O servidor valida de novo.
 */

const CNPJ_FORMAT = /^[0-9A-Z]{12}[0-9]{2}$/;
const WEIGHTS = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2];

function checkDigit(chars: string): number {
  const weights = WEIGHTS.slice(WEIGHTS.length - chars.length);
  let total = 0;
  for (let i = 0; i < chars.length; i++) total += (chars.charCodeAt(i) - 48) * weights[i];
  const remainder = total % 11;
  return remainder < 2 ? 0 : 11 - remainder;
}

/** Os 14 caracteres de um CNPJ válido (maiúsculo, sem máscara), ou `null`. */
export function cnpjDigits(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  // isascii antes do upper(): 'ſ'.toUpperCase() é 'S' e passaria pelo formato
  if (!/^[\x00-\x7F]*$/.test(trimmed)) return null;
  const cleaned = trimmed.replace(/[./\- ]/g, "").toUpperCase();
  if (!CNPJ_FORMAT.test(cleaned) || new Set(cleaned).size === 1) return null;
  const first = checkDigit(cleaned.slice(0, 12));
  const second = checkDigit(cleaned.slice(0, 12) + first);
  return cleaned.slice(12) === `${first}${second}` ? cleaned : null;
}

/**
 * Erro do CNPJ enquanto a pessoa digita, antes de enviar o formulário.
 * Não acusa nada com o campo vazio nem com o valor pela metade; acusa ao completar
 * os 14 caracteres ou ao sair do campo (`blurred`).
 */
export function cnpjLiveError(value: string, blurred: boolean): string | undefined {
  const cleaned = value.replace(/[./\- ]/g, "");
  if (cleaned.length === 0) return undefined;
  if (cleaned.length < 14) return blurred ? "Informe os 14 caracteres do CNPJ." : undefined;
  return cnpjDigits(value) === null ? "CNPJ inválido." : undefined;
}

/** Máscara progressiva do campo: `11222` vira `11.222`, e só entram até 14 caracteres. */
export function formatCnpjInput(raw: string): string {
  const d = raw
    .replace(/[^0-9A-Za-z]/g, "")
    .toUpperCase()
    .slice(0, 14);
  if (d.length <= 2) return d;
  if (d.length <= 5) return `${d.slice(0, 2)}.${d.slice(2)}`;
  if (d.length <= 8) return `${d.slice(0, 2)}.${d.slice(2, 5)}.${d.slice(5)}`;
  if (d.length <= 12) return `${d.slice(0, 2)}.${d.slice(2, 5)}.${d.slice(5, 8)}/${d.slice(8)}`;
  return `${d.slice(0, 2)}.${d.slice(2, 5)}.${d.slice(5, 8)}/${d.slice(8, 12)}-${d.slice(12)}`;
}
