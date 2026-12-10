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

export type StoredFile = {
  kind: string;
  sha256: string;
  size_bytes: number;
  content_type: string;
  version_id: string;
};

/** `GET /api/evidences/{id}` (REQ13). */
export type EvidenceDetail = EvidenceSummary & {
  retention_until: string;
  images: number;
  videos: number;
  /** Só vem quando quem vê é o próprio autor; para os demais, o nome sai dos membros. */
  owner_email: string | null;
  files: StoredFile[];
};

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isUuid(value: string): boolean {
  return UUID_RE.test(value);
}

/** `null` quando não existe ou é de outro tenant (o serviço responde 404 nos dois casos). */
export async function getEvidence(id: string): Promise<EvidenceDetail | null> {
  if (!isUuid(id)) return null;
  const res = await gatewayFetch<EvidenceDetail>(`/api/evidences/${id}`);
  if (res.ok) return res.data;
  if (res.error.status === 401) redirect("/sessao/expirada");
  if (res.error.status === 404) return null;
  throw new Error(res.error.message);
}

/** Evento de `GET /api/evidences/{id}/audit` (RF20, #36). */
export type TimelineEvent = { occurred_at: string; service: string; action: string; outcome: string };

const ACTION_LABELS: Record<string, string> = {
  "capture.capture.requested": "Captura solicitada",
  "capture.capture.started": "Captura iniciada",
  "capture.capture.completed": "Captura concluída",
  "capture.capture.failed": "Captura falhou",
  "storage.evidence.stored": "Prova armazenada",
  "storage.evidence.viewed": "Prova visualizada",
  "storage.evidence.downloaded": "Arquivo baixado",
  "storage.evidence.integrity_violation": "Falha na conferência de integridade",
  "payment.credits.debited": "Créditos debitados",
  "payment.credits.refunded": "Créditos devolvidos",
};

export function actionLabel(action: string): string {
  return ACTION_LABELS[action] ?? action;
}

/** A linha do tempo é complemento: se falhar, a página da prova segue (`null`). */
export async function getTimeline(id: string): Promise<TimelineEvent[] | null> {
  const res = await gatewayFetch<TimelineEvent[]>(`/api/evidences/${id}/audit`);
  if (res.ok) return res.data;
  if (res.error.status === 401) redirect("/sessao/expirada");
  return null;
}
