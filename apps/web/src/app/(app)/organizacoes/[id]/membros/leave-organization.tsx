"use client";

import { startTransition, useState } from "react";

import { Button } from "@/components/ui/button";

import { leaveOrganizationAction } from "./actions";

/** Qualquer membro pode sair; o último admin recebe o erro `last_admin` do backend. */
export function LeaveOrganization({ organizationId, name }: { organizationId: number; name: string }) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");

  function handleLeave() {
    if (!confirm(`Sair de ${name}? Você perde o acesso aos créditos e provas da organização.`)) return;
    setError("");
    setPending(true);
    startTransition(async () => {
      // Em caso de sucesso a action redireciona; só volta aqui quando falha.
      const result = await leaveOrganizationAction(organizationId);
      setPending(false);
      if (result && !result.ok) setError(result.message);
    });
  }

  return (
    <div className="flex flex-col items-start gap-2">
      <Button variant="secondary" pending={pending} onClick={handleLeave}>
        Sair da organização
      </Button>
      {error && (
        <p role="alert" className="text-sm font-medium text-error">
          {error}
        </p>
      )}
    </div>
  );
}
