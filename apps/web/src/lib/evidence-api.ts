import "server-only";

import { redirect } from "next/navigation";

import type { Capture, CapturePrices, CaptureType, Evidence, EvidenceDetail } from "./evidence";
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
