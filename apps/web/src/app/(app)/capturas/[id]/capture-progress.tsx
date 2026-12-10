"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { Alert } from "@/components/ui/alert";
import { buttonClasses } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Stepper } from "@/components/ui/stepper";
import { captureStatusLabel, evidenceDate, type Capture } from "@/lib/evidence";

import { readCapture } from "../actions";

const steps = (["queued", "processing", "storing", "completed"] as const).map((id) => ({ id, label: captureStatusLabel[id] }));
const reasons: Record<string, string> = {
  auth_required: "O site exige login.",
  blocked_url: "O endereço não está disponível para captura.",
  queue_unavailable: "A fila de captura está indisponível.",
  capture_type_unavailable: "Este tipo de registro está indisponível.",
  video_too_large: "O vídeo ultrapassou o tamanho permitido.",
  timeout: "O site demorou a responder.",
};

export function CaptureProgress({ initial }: { initial: Capture }) {
  const [capture, setCapture] = useState(initial);
  const [error, setError] = useState(false);

  const pending = capture.status !== "completed" && capture.status !== "failed";
  useEffect(() => {
    if (!pending) return;
    let active = true;
    let timeout: ReturnType<typeof setTimeout>;
    async function update() {
      try {
        const result = await readCapture(initial.id);
        if (!active) return;
        if (result?.ok) {
          setCapture(result.data);
          setError(false);
        } else {
          setError(true);
        }
      } catch {
        if (active) setError(true);
      } finally {
        if (active) timeout = setTimeout(update, 2000);
      }
    }
    timeout = setTimeout(update, 2000);
    return () => {
      active = false;
      clearTimeout(timeout);
    };
  }, [pending, initial.id]);

  return (
    <Card className="flex max-w-3xl flex-col gap-6">
      <p className="break-all text-body-sm">{capture.url}</p>
      {capture.status === "failed" ? (
        <Alert tone="error" title="Não foi possível concluir o registro">
          {reasons[capture.error_code ?? ""] ?? "Ocorreu uma falha durante a captura."} Confira a devolução dos créditos no extrato.
        </Alert>
      ) : (
        <Stepper steps={steps} current={steps.findIndex((step) => step.id === capture.status) + 1} label="Progresso do registro" />
      )}
      {error && <Alert tone="warning">A atualização está indisponível. Tentando consultar novamente.</Alert>}
      <p role="status">{captureStatusLabel[capture.status]} · Solicitada em {evidenceDate(capture.requested_at)}</p>
      {capture.evidence_id && (
        <Link href={`/provas/${capture.evidence_id}`} className={buttonClasses("primary")}>Abrir prova</Link>
      )}
      {capture.status === "failed" && (
        <Link href="/creditos/extrato" className={buttonClasses("secondary")}>Consultar extrato</Link>
      )}
    </Card>
  );
}
