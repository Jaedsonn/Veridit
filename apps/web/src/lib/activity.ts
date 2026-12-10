import "server-only";

import { redirect } from "next/navigation";

import { gatewayFetch } from "./gateway";

/** Item de `GET /api/audit/me` e `/api/audit/tenant` (RF20, #34, #110); o texto já vem em português. */
export type Activity = {
  id: number;
  occurred_at: string;
  action: string;
  label: string;
  outcome: "success" | "failure";
  ip: string | null;
  resource_type: string | null;
  resource_id: string | null;
  /** Só na trilha da organização. */
  actor_id?: number | null;
};

export type ActivityPage = { items: Activity[]; next_cursor: number | null };
export type ActivityScope = "me" | "tenant";

/** Ações que a pessoa pode filtrar (o filtro do backend é por ação exata). */
export const ACTIVITY_FILTERS: { action: string; label: string }[] = [
  { action: "auth.session.login_succeeded", label: "Entradas na conta" },
  { action: "auth.session.login_failed", label: "Tentativas de entrada recusadas" },
  { action: "auth.password.changed", label: "Trocas de senha" },
  { action: "auth.mfa.failed", label: "Falhas no segundo fator" },
  { action: "payment.order.paid", label: "Pagamentos confirmados" },
  { action: "payment.credits.debited", label: "Créditos usados" },
  { action: "capture.capture.requested", label: "Capturas solicitadas" },
  { action: "storage.evidence.downloaded", label: "Downloads de provas" },
];

/** Eventos que merecem destaque de segurança, mesmo quando o backend os marca como sucesso. */
const SECURITY_ACTIONS = new Set([
  "auth.session.login_failed",
  "auth.session.refresh_reuse_detected",
  "auth.mfa.failed",
  "auth.password.reset_failed",
  "auth.email.verification_failed",
]);

export function isSecurityEvent(activity: Activity): boolean {
  return SECURITY_ACTIONS.has(activity.action) || (activity.action.startsWith("auth.") && activity.outcome === "failure");
}

export async function getActivity(
  scope: ActivityScope,
  options: { cursor?: number; action?: string; limit?: number },
): Promise<{ ok: true; data: ActivityPage } | { ok: false; status: number; message: string }> {
  const query = new URLSearchParams({ limit: String(options.limit ?? 20) });
  if (options.cursor) query.set("cursor", String(options.cursor));
  if (options.action) query.set("action", options.action);
  const res = await gatewayFetch<ActivityPage>(`/api/audit/${scope}?${query}`);
  if (res.ok) return { ok: true, data: res.data };
  if (res.error.status === 401) redirect("/sessao/expirada");
  return { ok: false, status: res.error.status, message: res.error.message };
}
