"use client";

import { useActionState, useState } from "react";

import { useClientValidation } from "@/components/forms/use-client-validation";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { RadioGroup } from "@/components/ui/radio-group";
import { initialFormState } from "@/lib/form-state";
import { addMemberSchema } from "@/lib/validation/organizations";

import { addMemberAction } from "./actions";

const ROLE_OPTIONS = [
  { value: "member", label: "Membro", description: "Usa créditos e registra provas da organização." },
  { value: "admin", label: "Administrador", description: "Também gerencia os membros da organização." },
];

export function AddMemberForm({ organizationId }: { organizationId: number }) {
  const boundAction = addMemberAction.bind(null, organizationId);
  const [state, formAction, pending] = useActionState(boundAction, initialFormState);
  const { errors, onSubmit } = useClientValidation(addMemberSchema, state.fieldErrors);
  const v = state.status === "error" ? (state.values ?? {}) : {};
  const [role, setRole] = useState(v.role ?? "member");

  return (
    <form action={formAction} onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      {state.message && <Alert tone={state.status === "success" ? "success" : "error"}>{state.message}</Alert>}
      <FormField id="email" label="E-mail da pessoa:" error={errors.email} hint="Ela precisa já ter uma conta ativa no Veriditi." required>
        <Input type="email" name="email" autoComplete="email" defaultValue={v.email} required />
      </FormField>
      <FormField id="role" label="Papel:" error={errors.role} group required>
        <RadioGroup
          name="role"
          options={ROLE_OPTIONS}
          value={role}
          onValueChange={setRole}
          invalid={Boolean(errors.role)}
          columns={2}
        />
      </FormField>
      <div>
        <Button type="submit" pending={pending}>
          Adicionar membro
        </Button>
      </div>
    </form>
  );
}
