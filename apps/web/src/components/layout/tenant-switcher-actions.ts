"use server";

import { revalidatePath } from "next/cache";

import { gatewayFetch } from "@/lib/gateway";
import { getRefreshToken, setActiveTenantToken } from "@/lib/session";

export type SwitchContextResult = { ok: true } | { ok: false; message: string };

/** Troca o tenant ativo da sessão (#111, #105): organização ou a própria conta (`organizationId`). */
export async function switchContextAction(organizationId: number): Promise<SwitchContextResult> {
  const refreshToken = await getRefreshToken();
  if (!refreshToken) return { ok: false, message: "Sua sessão expirou. Entre novamente." };

  const res = await gatewayFetch<{ access_token: string; token_type: string; expires_in: number }>(
    "/api/auth/context",
    { method: "POST", body: { organization_id: organizationId, refresh_token: refreshToken } },
  );

  if (!res.ok) return { ok: false, message: res.error.message };

  await setActiveTenantToken(res.data);
  revalidatePath("/", "layout");
  return { ok: true };
}
