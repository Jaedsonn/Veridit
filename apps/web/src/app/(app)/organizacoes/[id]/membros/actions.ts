"use server";

import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import type { FormState } from "@/lib/form-state";
import { publicValues } from "@/lib/form-state";
import { gatewayFetch } from "@/lib/gateway";
import { switchContextAction } from "@/components/layout/tenant-switcher-actions";
import type { Member } from "@/lib/organizations";
import type { Role } from "@/lib/permissions";
import { fieldErrorsOf, formValues } from "@/lib/validation/auth";
import { addMemberSchema } from "@/lib/validation/organizations";
import { getCurrentUser } from "@/lib/user";

/** Adiciona quem já tem conta ativa (#104): convite por e-mail está fora do escopo. */
export async function addMemberAction(
  organizationId: number,
  _prev: FormState,
  form: FormData,
): Promise<FormState> {
  const values = formValues(form);
  const parsed = addMemberSchema.safeParse(values);
  if (!parsed.success) {
    return { status: "error", fieldErrors: fieldErrorsOf(parsed.error), values: publicValues(values) };
  }

  const res = await gatewayFetch<Member>(`/api/organizations/${organizationId}/members`, {
    method: "POST",
    body: { email: parsed.data.email, role: parsed.data.role },
  });

  if (!res.ok) {
    const { error } = res;
    if (error.status === 401) redirect("/sessao/expirada");
    // already_member e user_not_found são sobre o e-mail digitado (#112).
    if (error.code === "already_member" || error.code === "user_not_found") {
      return { status: "error", fieldErrors: { email: error.message }, values: publicValues(values) };
    }
    return { status: "error", message: error.message, values: publicValues(values) };
  }

  revalidatePath(`/organizacoes/${organizationId}/membros`);
  return { status: "success", message: "Membro adicionado." };
}

export type MemberMutationResult = { ok: true } | { ok: false; message: string };

export async function changeMemberRoleAction(
  organizationId: number,
  userId: number,
  role: Role,
): Promise<MemberMutationResult> {
  const res = await gatewayFetch(`/api/organizations/${organizationId}/members/${userId}`, {
    method: "PATCH",
    body: { role },
  });
  if (!res.ok) {
    if (res.error.status === 401) redirect("/sessao/expirada");
    return { ok: false, message: res.error.message };
  }
  revalidatePath(`/organizacoes/${organizationId}/membros`);
  return { ok: true };
}

export async function removeMemberAction(organizationId: number, userId: number): Promise<MemberMutationResult> {
  const res = await gatewayFetch(`/api/organizations/${organizationId}/members/${userId}`, { method: "DELETE" });
  if (!res.ok) {
    if (res.error.status === 401) redirect("/sessao/expirada");
    return { ok: false, message: res.error.message };
  }
  revalidatePath(`/organizacoes/${organizationId}/membros`);
  return { ok: true };
}

/**
 * Sai da organização (`POST /leave`). Se ela era o contexto ativo, volta antes para a conta
 * pessoal: o token de sessão ainda apontaria para um tenant do qual a pessoa já não faz parte.
 * `last_admin` (o último admin não sai) volta como mensagem.
 */
export async function leaveOrganizationAction(organizationId: number): Promise<MemberMutationResult> {
  const user = await getCurrentUser();
  const res = await gatewayFetch(`/api/organizations/${organizationId}/leave`, { method: "POST" });
  if (!res.ok) {
    if (res.error.status === 401) redirect("/sessao/expirada");
    return { ok: false, message: res.error.message };
  }
  if (user.active_tenant.kind === "organization" && user.active_tenant.id === organizationId) {
    const switched = await switchContextAction(user.id);
    if (!switched.ok) redirect("/sessao/expirada");
  }
  revalidatePath("/", "layout");
  redirect("/organizacoes");
}
