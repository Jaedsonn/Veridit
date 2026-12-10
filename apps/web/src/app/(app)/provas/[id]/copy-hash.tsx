"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { CheckIcon, CopyIcon } from "@/components/ui/icons";

/** Hash em fonte monoespaçada com botão de copiar. */
export function CopyHash({ hash, label }: { hash: string; label: string }) {
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(hash);
      setFailed(false);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      setFailed(true);
    }
  }

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-3">
        <code className="min-w-0 break-all rounded-2 bg-surface-container-2 px-3 py-2 font-mono text-xs">{hash}</code>
        <Button variant="secondary" onClick={copy} aria-label={`Copiar ${label}`}>
          {copied ? <CheckIcon className="size-4" /> : <CopyIcon className="size-4" />}
          {copied ? "Copiado" : "Copiar"}
        </Button>
      </div>
      {failed && (
        <p role="alert" className="text-sm font-medium text-error">
          Não foi possível copiar. Selecione o hash e copie manualmente.
        </p>
      )}
    </div>
  );
}
