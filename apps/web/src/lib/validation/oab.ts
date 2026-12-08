/**
 * Inscrição na OAB como o auth aceita (#60) e o estado da conferência manual no CNA (#64, ADR-030).
 *
 * Na entrada só valem principal (cadastro) e suplementar (perfil). `transitoria` e `estagiario`
 * existem no banco por causa de linhas antigas e só aparecem na leitura.
 */

export const OAB_UFS = [
  "AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA",
  "PB", "PE", "PI", "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO",
] as const;

export const OAB_KIND_LABELS = {
  principal: "Principal",
  suplementar: "Suplementar",
  transitoria: "Transitória",
  estagiario: "Estagiário(a)",
} as const;

export const OAB_STATUSES = ["pending", "verified", "rejected"] as const;
export const OAB_SITUATIONS = ["active", "suspended", "licensed", "cancelled", "transferred"] as const;

export type OabUf = (typeof OAB_UFS)[number];
export type OabKind = keyof typeof OAB_KIND_LABELS;
export type OabStatus = (typeof OAB_STATUSES)[number];
export type OabSituation = (typeof OAB_SITUATIONS)[number];

export const OAB_NUMBER_MESSAGE = "Informe o número da OAB com até 6 dígitos.";
export const OAB_UF_MESSAGE = "Escolha a UF da seccional.";

/** 1 a 6 dígitos e diferente de zero; zeros à esquerda o auth remove. */
export function isOabNumber(raw: unknown): boolean {
  return typeof raw === "string" && /^\d{1,6}$/.test(raw.trim()) && Number(raw) > 0;
}

export function isOabUf(raw: unknown): raw is OabUf {
  return OAB_UFS.includes(raw as OabUf);
}

export function oabKindLabel(kind: string): string {
  return OAB_KIND_LABELS[kind as OabKind] ?? kind;
}

const SITUATION_LABELS: Record<OabSituation, string> = {
  active: "Ativa",
  suspended: "Suspensa",
  licensed: "Licenciada",
  cancelled: "Cancelada",
  transferred: "Transferida",
};

export type OabBadge = { label: string; variant: "success" | "warning" | "error" | "neutral" };

/**
 * Selo de uma inscrição (§2A do plano da #64). "Verificada no CNA" só com a conferência do
 * operador (`verified`), a situação `active` e categoria de advogado; verificada fora de `active`
 * mostra a situação, nunca o selo.
 */
export function oabBadge(reg: { status: OabStatus; situation: OabSituation; kind: OabKind }): OabBadge {
  if (reg.status === "pending") return { label: "Aguardando conferência no CNA", variant: "warning" };
  if (reg.status === "rejected") return { label: "Não confirmada", variant: "error" };
  const lawyerKind = reg.kind === "principal" || reg.kind === "suplementar";
  if (reg.status === "verified" && reg.situation === "active" && lawyerKind) return { label: "Verificada no CNA", variant: "success" };
  return { label: SITUATION_LABELS[reg.situation] ?? reg.situation, variant: "neutral" };
}
