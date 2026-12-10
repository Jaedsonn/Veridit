export const CAPTURE_TYPES = ["screenshot", "video"] as const;
export type CaptureType = (typeof CAPTURE_TYPES)[number];
export type CaptureStatus = "queued" | "processing" | "storing" | "completed" | "failed";
export type FileKind = CaptureType | "html" | "manifest";

export const captureLabel: Record<CaptureType, string> = { screenshot: "Captura de tela", video: "Gravação de vídeo" };
export const fileLabel: Record<FileKind, string> = { ...captureLabel, html: "HTML da página", manifest: "Manifesto" };
export const captureStatusLabel: Record<CaptureStatus, string> = {
  queued: "Na fila", processing: "Capturando", storing: "Armazenando", completed: "Concluída", failed: "Falhou",
};

export const UUID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

export type Capture = {
  id: string;
  type: CaptureType;
  title: string;
  url: string;
  status: CaptureStatus;
  credits_charged: number;
  evidence_id: string | null;
  error_code: string | null;
  requested_at: string;
  started_at: string | null;
  finished_at: string | null;
};

export type CapturePrices = Record<CaptureType, number>;

export type Evidence = {
  evidence_id: string;
  title: string | null;
  url: string;
  started_at: string;
  finished_at: string;
  kinds: FileKind[];
  capture_source?: "automatic" | "interactive";
  manifest_sha256: string;
  created_by_user_id: number;
};

export type EvidenceDetail = Evidence & {
  created_at: string;
  retention_until: string;
  images: number;
  videos: number;
  owner_email: string | null;
  files: { kind: FileKind; sha256: string; size_bytes: number; content_type: string }[];
};

const dateTime = new Intl.DateTimeFormat("pt-BR", {
  dateStyle: "short", timeStyle: "short", timeZone: "America/Sao_Paulo",
});

export function evidenceDate(value: string | null): string {
  return value ? dateTime.format(new Date(value)) : "—";
}

export function evidenceTitle(evidence: Evidence): string {
  return evidence.title ?? evidence.url;
}

export function evidenceFile(id: string, file: FileKind | "package" | "report", inline = false): string {
  return `/provas/${id}/arquivos/${file}${inline ? "?visualizar=1" : ""}`;
}

/** Evento de `GET /api/evidences/{id}/audit` (RF20): pedido, armazenamento, visualizações e downloads. */
export type TimelineEvent = { occurred_at: string; service: string; action: string; outcome: string };

const ACTION_LABELS: Record<string, string> = {
  "capture.capture.requested": "Captura solicitada",
  "capture.capture.started": "Captura iniciada",
  "capture.capture.completed": "Captura concluída",
  "capture.capture.failed": "Captura falhou",
  "payment.credits.debited": "Créditos debitados",
  "payment.credits.refunded": "Créditos devolvidos",
  "storage.evidence.stored": "Prova armazenada",
  "storage.evidence.viewed": "Prova visualizada",
  "storage.evidence.downloaded": "Arquivo baixado",
  "storage.evidence.report_generated": "Relatório gerado",
  "storage.evidence.integrity_violation": "Falha na conferência de integridade",
};

export function timelineLabel(action: string): string {
  return ACTION_LABELS[action] ?? action;
}
