import "server-only";

import { redirect } from "next/navigation";

import type { Capture, CapturePrices, CaptureType, Evidence, EvidenceDetail, TimelineEvent } from "./evidence";
import { gatewayFetch } from "./gateway";

type Page<T> = { items: T[]; next_cursor: string | null };

export async function getCapturePrices(): Promise<CapturePrices | null> {
  const result = await gatewayFetch<CapturePrices>("/api/captures/prices");
  if (result.ok) return result.data;
  if (result.error.status === 401) redirect("/sessao/expirada");
  return null;
}

export async function getCaptures(limit: number): Promise<Page<Capture> | null> {
  const result = await gatewayFetch<Page<Capture>>(`/api/captures?limit=${limit}`);
  if (result.ok) return result.data;
  if (result.error.status === 401) redirect("/sessao/expirada");
  return null;
}

export async function getEvidencePage(options: { limit: number; kind?: CaptureType; cursor?: string }) {
  const query = new URLSearchParams({ limit: String(options.limit) });
  if (options.kind) query.set("kind", options.kind);
  if (options.cursor) query.set("cursor", options.cursor);
  return gatewayFetch<Page<Evidence>>(`/api/evidences?${query}`);
}

export function getEvidence(id: string) {
  return gatewayFetch<EvidenceDetail>(`/api/evidences/${id}`);
}

/** Complemento da página da prova: se falhar, a página segue sem a linha do tempo (`null`). */
export async function getTimeline(id: string): Promise<TimelineEvent[] | null> {
  const result = await gatewayFetch<TimelineEvent[]>(`/api/evidences/${id}/audit`);
  if (result.ok) return result.data;
  if (result.error.status === 401) redirect("/sessao/expirada");
  return null;
}

/** Nomes dos membros da organização ativa, para dizer quem pediu cada prova; vazio fora dela. */
export async function getAuthorNames(tenant: { kind: string; id: number }): Promise<Map<number, string>> {
  if (tenant.kind !== "organization") return new Map();
  const result = await gatewayFetch<{ user_id: number; name: string }[]>(`/api/organizations/${tenant.id}/members`);
  return new Map(result.ok ? result.data.map((m) => [m.user_id, m.name]) : []);
}
