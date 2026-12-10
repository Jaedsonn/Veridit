"use client";

import { useActionState } from "react";

import { useClientValidation } from "@/components/forms/use-client-validation";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { initialFormState } from "@/lib/form-state";
import { formatCnpjInput } from "@/lib/validation/cnpj";
import { organizationSchema } from "@/lib/validation/organizations";

import { createOrganizationAction } from "./actions";

export function CreateOrganizationForm() {
  const [state, formAction, pending] = useActionState(createOrganizationAction, initialFormState);
  const { errors, onSubmit } = useClientValidation(organizationSchema, state.fieldErrors);
  const v = state.status === "error" ? (state.values ?? {}) : {};

  return (
    <form action={formAction} onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      {state.message && <Alert tone={state.status === "success" ? "success" : "error"}>{state.message}</Alert>}
      <div className="grid gap-4 sm:grid-cols-2">
        <FormField id="cnpj" label="CNPJ:" error={errors.cnpj} required>
          <Input
            name="cnpj"
            autoComplete="off"
            maxLength={18}
            defaultValue={v.cnpj}
            onChange={(e) => {
              e.target.value = formatCnpjInput(e.target.value);
            }}
            required
          />
        </FormField>
        <FormField id="legalName" label="Razão social:" error={errors.legalName} required>
          <Input name="legalName" autoComplete="organization" maxLength={150} defaultValue={v.legalName} required />
        </FormField>
      </div>
      <FormField id="tradeName" label="Nome fantasia (opcional):" error={errors.tradeName}>
        <Input name="tradeName" autoComplete="off" maxLength={120} defaultValue={v.tradeName} />
      </FormField>
      <div>
        <Button type="submit" pending={pending}>
          Criar organização
        </Button>
      </div>
    </form>
  );
}
