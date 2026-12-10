import "server-only";

import { redirect } from "next/navigation";

import { gatewayFetch } from "./gateway";

export type CaptureType = "screenshot" | "video";
export type CaptureStatus = "queued" | "processing" | "storing" | "completed" | "failed";

/** Contrato de `GET /api/captures/{id}` (#29). */
export type Capture = {
  id: string;
  type: CaptureType;
  device: "desktop" | "mobile";
  duration_seconds: number | null;
  title: string;
  url: string;
  notes: string | null;
  status: CaptureStatus;
  credits_charged: number;
  evidence_id: string | null;
  manifest_sha256: string | null;
  error_code: string | null;
  attempts: number;
  requested_at: string;
  started_at: string | null;
  finished_at: string | null;
  created_by_user_id: number;
};

export type CapturePrices = Record<CaptureType, number>;

/** Custo em créditos de cada tipo; `null` se o serviço estiver fora (a tela avisa e segue). */
export async function getPrices(): Promise<CapturePrices | null> {
  const res = await gatewayFetch<CapturePrices>("/api/captures/prices");
  if (res.ok) return res.data;
  if (res.error.status === 401) redirect("/sessao/expirada");
  return null;
}

/** `null` quando não existe ou é de outro tenant (404 nos dois casos). */
export async function getCapture(id: string): Promise<Capture | null> {
  const res = await gatewayFetch<Capture>(`/api/captures/${id}`);
  if (res.ok) return res.data;
  if (res.error.status === 401) redirect("/sessao/expirada");
  if (res.error.status === 404) return null;
  throw new Error(res.error.message);
}
