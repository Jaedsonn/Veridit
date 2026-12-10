import "server-only";

import { redirect } from "next/navigation";
import { cache } from "react";

import { gatewayFetch } from "./gateway";
import type { Role } from "./permissions";
import type { OabKind, OabSituation, OabStatus, OabUf } from "./validation/oab";

/**
 * Inscrição principal em vigor, lida de `oab_registrations` (#64). `status` é a conferência do
 * operador no CNA (ADR-030); `situation`, a situação da inscrição na OAB.
 */
export type ProfileOab = {
  number: string;
  uf: OabUf;
  kind: OabKind;
  status: OabStatus;
  situation: OabSituation;
};

/** Uma das inscrições da pessoa (`GET /api/me` e `/api/me/oab-registrations`). */
export type OabRegistration = ProfileOab & {
  id: number;
  inscribed_at: string | null;
  verified_at: string | null;
};

/** Tenant da sessão atual (#105): a conta pessoal ou uma organização. */
export type ActiveTenant = {
  id: number;
  kind: "personal" | "organization";
  role: Role;
};

/** Organização de que a pessoa é membro (#105), para o seletor de contexto. */
export type ProfileOrganization = {
  id: number;
  legal_name: string;
  trade_name: string | null;
  role: Role;
};

/** Contrato de `GET /api/me` (#10; tipo, CPF mascarado e OAB na #60; inscrições na #64). */
export type Profile = {
  id: number;
  name: string;
  email: string;
  status: "pending_verification" | "active" | "blocked";
  email_verified_at: string | null;
  created_at: string;
  user_type: "common" | "lawyer";
  /** Só o meio do CPF (`***.982.247-**`): o número inteiro não sai do auth. */
  cpf_masked: string;
  oab: ProfileOab | null;
  /** Sem MFA a área logada manda para /mfa/configurar (#20). */
  mfa_enabled: boolean;
  oab_registrations: OabRegistration[];
  active_tenant: ActiveTenant;
  organizations: ProfileOrganization[];
};

/** Nome do tenant ativo para exibir na interface (#111). */
export function tenantName(user: Pick<Profile, "name" | "active_tenant" | "organizations">): string {
  if (user.active_tenant.kind === "personal") return user.name;
  const org = user.organizations.find((o) => o.id === user.active_tenant.id);
  return org?.trade_name ?? org?.legal_name ?? "Organização";
}

/**
 * Data Access Layer do usuário logado. `cache` evita buscar o perfil duas vezes
 * no mesmo request (layout + página).
 */
export const getCurrentUser = cache(async (): Promise<Profile> => {
  const res = await gatewayFetch<Profile>("/api/me");
  if (res.ok) return res.data;
  if (res.error.status === 401) redirect("/sessao/expirada");
  throw new Error(res.error.message);
});
