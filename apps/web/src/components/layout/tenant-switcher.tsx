"use client";

import { useRouter } from "next/navigation";
import { startTransition, useId, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import type { Role } from "@/lib/permissions";
import type { ActiveTenant, ProfileOrganization } from "@/lib/user";

import { switchContextAction } from "./tenant-switcher-actions";

const ROLE_LABELS: Record<Role, string> = { admin: "Admin", member: "Membro" };

/**
 * Seletor de conta (#111, RF24): conta pessoal + organizações de que a pessoa é membro.
 * Some sozinho quando não há nenhuma organização, pra não poluir o cartão do usuário.
 */
export function TenantSwitcher({
  userId,
  userName,
  activeTenant,
  organizations,
}: {
  userId: number;
  userName: string;
  activeTenant: ActiveTenant;
  organizations: ProfileOrganization[];
}) {
  const id = useId();
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (organizations.length === 0) return null;

  const current = activeTenant.kind === "personal" ? userId : activeTenant.id;

  function handleChange(value: string) {
    const organizationId = Number(value);
    setError(null);
    setPending(true);
    startTransition(async () => {
      const result = await switchContextAction(organizationId);
      setPending(false);
      if (!result.ok) {
        setError(result.message);
        return;
      }
      router.refresh();
    });
  }

  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-baseline justify-between gap-2">
        <label htmlFor={id} className="sr-only">
          Conta ativa
        </label>
        <Badge variant="neutral" className="text-[0.6875rem]">
          {ROLE_LABELS[activeTenant.role]}
        </Badge>
      </div>
      <Select
        id={id}
        value={String(current)}
        disabled={pending}
        onChange={(e) => handleChange(e.target.value)}
        className="text-sm"
      >
        <option value={userId}>{userName} (conta pessoal)</option>
        {organizations.map((org) => (
          <option key={org.id} value={org.id}>
            {org.trade_name ?? org.legal_name}
          </option>
        ))}
      </Select>
      {error && (
        <p role="alert" className="text-xs text-error">
          {error}
        </p>
      )}
    </div>
  );
}
