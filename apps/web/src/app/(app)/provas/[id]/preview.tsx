"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";

/**
 * Visualização sob demanda. Carrega o arquivo pelo mesmo caminho do download (conferido pelo
 * hash) e por isso só abre quando a pessoa pede: cada carga entra na linha do tempo.
 */
export function Preview({ evidenceId, kind }: { evidenceId: string; kind: "screenshot" | "video" }) {
  const [open, setOpen] = useState(false);
  const src = `/provas/${evidenceId}/arquivo?tipo=${kind}`;

  if (!open) {
    return (
      <Button variant="ghost" onClick={() => setOpen(true)}>
        Visualizar
      </Button>
    );
  }
  return (
    <div className="flex w-full flex-col items-start gap-2">
      {kind === "video" ? (
        <video src={src} controls preload="metadata" className="max-h-[32rem] w-full rounded-3 bg-black" />
      ) : (
        // eslint-disable-next-line @next/next/no-img-element -- stream autenticado do BFF, não otimizável
        <img src={src} alt="Captura de tela registrada" className="max-h-[32rem] w-auto max-w-full rounded-3 border border-border-1" />
      )}
      <Button variant="ghost" onClick={() => setOpen(false)}>
        Fechar visualização
      </Button>
    </div>
  );
}
