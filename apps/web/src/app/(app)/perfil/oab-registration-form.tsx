"use client";

import { useActionState, useState } from "react";

import { useClientValidation } from "@/components/forms/use-client-validation";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { initialFormState } from "@/lib/form-state";
import { oabRegistrationSchema } from "@/lib/validation/auth";
import { OAB_UFS } from "@/lib/validation/oab";

import { addOabRegistrationAction } from "./actions";

/** Inscrição suplementar em outra seccional (#64, D-U8b). */
export function OabRegistrationForm() {
  const [state, formAction, pending] = useActionState(addOabRegistrationAction, initialFormState);
  const { errors, onSubmit } = useClientValidation(oabRegistrationSchema, state.fieldErrors);
  const v = state.status === "error" ? (state.values ?? {}) : {};
  const [oabUf, setOabUf] = useState(v.oabUf ?? "");

  return (
    <form action={formAction} onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
      {state.message && <Alert tone={state.status === "success" ? "success" : "error"}>{state.message}</Alert>}
      <div className="grid gap-4 sm:grid-cols-[2fr_1fr]">
        <FormField id="oabNumber" label="Número da suplementar:" error={errors.oabNumber}>
          <Input
            name="oabNumber"
            inputMode="numeric"
            pattern="[0-9]*"
            autoComplete="off"
            maxLength={6}
            defaultValue={v.oabNumber}
            required
          />
        </FormField>
        <FormField id="oabUf" label="UF:" error={errors.oabUf}>
          <Select name="oabUf" value={oabUf} onChange={(e) => setOabUf(e.target.value)} required>
            <option value="" disabled>
              UF
            </option>
            {OAB_UFS.map((uf) => (
              <option key={uf} value={uf}>
                {uf}
              </option>
            ))}
          </Select>
        </FormField>
      </div>
      <div>
        <Button type="submit" pending={pending}>
          Adicionar suplementar
        </Button>
      </div>
    </form>
  );
}
