"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";

export function CopyHash({ hash }: { hash: string }) {
  const [message, setMessage] = useState("");

  async function copy() {
    try {
      await navigator.clipboard.writeText(hash);
      setMessage("Hash copiado.");
    } catch {
      setMessage("Selecione o hash e copie manualmente.");
    }
  }

  return (
    <div className="flex flex-col items-start gap-2">
      <code className="break-all text-sm">{hash}</code>
      <Button variant="secondary" onClick={copy}>Copiar hash</Button>
      <span role="status" className="text-body-sm">{message}</span>
    </div>
  );
}
