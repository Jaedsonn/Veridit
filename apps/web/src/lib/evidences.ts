import "server-only";

import { redirect } from "next/navigation";

import { gatewayFetch } from "./gateway";

/** Tipos de arquivo que a pessoa vê. O `manifest` é interno do storage e nunca é listado. */
export type EvidenceKind = "screenshot" | "video" | "html";
export const EVIDENCE_KINDS: readonly EvidenceKind[] = ["screenshot", "video", "html"];

export const KIND_LABELS: Record<EvidenceKind, string> = {
  screenshot: "Captura de tela",
  video: "Vídeo",
  html: "HTML",
};

/** Item de `GET /api/evidences` (REQ12): provas do tenant ativo, de qualquer membro. */
export type EvidenceSummary = {
  evidence_id: string;
  capture_id: string;
  title: string | null;
  url: string;
  started_at: string;
  finished_at: string;
  kinds: string[];
  manifest_sha256: string;
  created_at: string;
  created_by_user_id: number;
};

export type EvidencePage = { items: EvidenceSummary[]; next_cursor: string | null };

export function isEvidenceKind(value: string | undefined): value is EvidenceKind {
  return EVIDENCE_KINDS.includes(value as EvidenceKind);
}

export async function getEvidencePage(opts: {
  cursor?: string;
  kind?: EvidenceKind;
  limit?: number;
}): Promise<EvidencePage> {
  const params = new URLSearchParams({ limit: String(opts.limit ?? 20) });
  if (opts.cursor) params.set("cursor", opts.cursor);
  if (opts.kind) params.set("kind", opts.kind);
  const res = await gatewayFetch<EvidencePage>(`/api/evidences?${params}`);
  if (res.ok) return res.data;
  if (res.error.status === 401) redirect("/sessao/expirada");
  throw new Error(res.error.message);
}
