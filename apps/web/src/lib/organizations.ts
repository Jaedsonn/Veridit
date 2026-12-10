import "server-only";

import { notFound, redirect } from "next/navigation";
import { cache } from "react";

import { gatewayFetch } from "./gateway";
import type { Role } from "./permissions";

/** Organização de que a pessoa é membro, com o papel dela (`GET/POST /api/organizations`, #104). */
export type Organization = {
  id: number;
  cnpj: string;
  legal_name: string;
  trade_name: string | null;
  role: Role;
  created_at: string;
};

/** Membro visto por quem não gerencia a organização: sem e-mail (D-U10). */
export type Member = {
  user_id: number;
  name: string;
  email?: string;
  role: Role;
  added_at: string;
};

export const getOrganizations = cache(async (): Promise<Organization[]> => {
  const res = await gatewayFetch<Organization[]>("/api/organizations");
  if (res.ok) return res.data;
  if (res.error.status === 401) redirect("/sessao/expirada");
  throw new Error(res.error.message);
});

/** `notFound()` quando a organização não existe ou a pessoa não é membro dela (mesma resposta). */
export async function getOrganization(organizationId: number): Promise<Organization> {
  const organization = (await getOrganizations()).find((o) => o.id === organizationId);
  if (!organization) notFound();
  return organization;
}

export async function getMembers(organizationId: number): Promise<Member[]> {
  const res = await gatewayFetch<Member[]>(`/api/organizations/${organizationId}/members`);
  if (res.ok) return res.data;
  if (res.error.status === 401) redirect("/sessao/expirada");
  if (res.error.status === 404) notFound();
  throw new Error(res.error.message);
}
