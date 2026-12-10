"use server";

import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import type { FormState } from "@/lib/form-state";
import { publicValues } from "@/lib/form-state";
import { gatewayFetch } from "@/lib/gateway";
import type { Organization } from "@/lib/organizations";
import { fieldErrorsOf, formValues } from "@/lib/validation/auth";
import { organizationSchema } from "@/lib/validation/organizations";

/** Cria a organização; quem cria entra como `admin` (#104, RF23). */
export async function createOrganizationAction(_prev: FormState, form: FormData): Promise<FormState> {
  const values = formValues(form);
  const parsed = organizationSchema.safeParse(values);
  if (!parsed.success) {
    return { status: "error", fieldErrors: fieldErrorsOf(parsed.error), values: publicValues(values) };
  }

  const res = await gatewayFetch<Organization>("/api/organizations", {
    method: "POST",
    body: {
      cnpj: parsed.data.cnpj,
      legal_name: parsed.data.legalName,
      trade_name: parsed.data.tradeName || null,
    },
  });

  if (!res.ok) {
    const { error } = res;
    if (error.status === 401) redirect("/sessao/expirada");
    const fieldErrors: Record<string, string> = {};
    if (error.fieldErrors.cnpj) fieldErrors.cnpj = error.fieldErrors.cnpj;
    if (error.code === "cnpj_already_registered") fieldErrors.cnpj = error.message;
    return {
      status: "error",
      message: Object.keys(fieldErrors).length ? undefined : error.message,
      fieldErrors,
      values: publicValues(values),
    };
  }

  // A sidebar (seletor de conta) e a lista precisam ver a organização nova.
  revalidatePath("/organizacoes");
  revalidatePath("/", "layout");
  return { status: "success", message: "Organização criada." };
}
