"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { buttonClasses } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { ResultState } from "@/components/ui/result-state";
import { Spinner } from "@/components/ui/spinner";
import { Stepper } from "@/components/ui/stepper";
import type { Capture, CaptureStatus } from "@/lib/captures";
import { creditsLabel } from "@/lib/money";

import { pollCaptureAction } from "../actions";

const POLL_MS = 2000;

const STEPS = [
  { id: "queued", label: "Na fila" },
  { id: "processing", label: "Capturando" },
  { id: "storing", label: "Armazenando" },
  { id: "completed", label: "Concluída" },
];

/** Posição no stepper; `completed` passa do fim para marcar tudo como concluído. */
const POSITION: Record<Exclude<CaptureStatus, "failed">, number> = {
  queued: 1,
  processing: 2,
  storing: 3,
  completed: 5,
};

export function CaptureTracker({ initialCapture }: { initialCapture: Capture }) {
  const [capture, setCapture] = useState(initialCapture);
  const final = capture.status === "completed" || capture.status === "failed";

  useEffect(() => {
    if (final) return;
    const poll = setInterval(async () => {
      const res = await pollCaptureAction(capture.id);
      if (res.ok) setCapture(res.capture);
    }, POLL_MS);
    return () => clearInterval(poll);
  }, [final, capture.id]);

  if (capture.status === "failed") {
    return (
      <Card className="flex flex-col gap-6">
        <ResultState
          tone="error"
          title="Não foi possível concluir a captura"
          actions={
            <>
              <Link href="/capturas/nova" className={buttonClasses("primary")}>
                Tentar de novo
              </Link>
              <Link href="/creditos/extrato" className={buttonClasses("secondary")}>
                Ver extrato
              </Link>
            </>
          }
        >
          <p>
            Os créditos foram devolvidos à carteira
            {capture.credits_charged > 0 && <> ({creditsLabel(capture.credits_charged)})</>}. Confira o endereço e tente
            novamente.
          </p>
        </ResultState>
      </Card>
    );
  }

  const current = POSITION[capture.status];

  return (
    <Card aria-labelledby="andamento-title" className="flex flex-col gap-6">
      <CardHeader titleId="andamento-title" title={capture.title} description={capture.url} divider />
      <Stepper steps={STEPS} current={current} label="Andamento da captura" />
      {capture.status === "completed" ? (
        <ResultState
          tone="success"
          title="Prova registrada"
          actions={
            capture.evidence_id ? (
              <Link href={`/provas/${capture.evidence_id}`} className={buttonClasses("primary")}>
                Ver a prova
              </Link>
            ) : (
              <Link href="/provas" className={buttonClasses("primary")}>
                Minhas provas
              </Link>
            )
          }
        >
          <p>O arquivo foi guardado e o hash SHA-256 está registrado.</p>
        </ResultState>
      ) : (
        <div className="flex items-center gap-3 text-sm text-on-surface-2">
          <Spinner label="Acompanhando a captura" />
          <span>Isto leva alguns instantes. Você pode sair desta tela: a prova aparece em Minhas provas.</span>
        </div>
      )}
    </Card>
  );
}
