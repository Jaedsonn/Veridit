"use client";

import { useSearchParams } from "next/navigation";
import { useActionState } from "react";

import { useClientValidation } from "@/components/forms/use-client-validation";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { PasswordInput } from "@/components/ui/password-input";
import { TextLink } from "@/components/ui/text-link";
import { initialFormState } from "@/lib/form-state";
import { loginSchema } from "@/lib/validation/auth";

import { loginAction } from "./actions";

/**
 * /entrar também fica preservada num `<Activity>` (cacheComponents): sem o `key`, um erro
 * ou o e-mail de uma tentativa anterior (conta A) apareceriam em /entrar?email=B.
 */
export function LoginForm() {
  const params = useSearchParams();
  return <LoginFormFor key={params.get("email")?.trim().toLowerCase() ?? ""} />;
}

function LoginFormFor() {
  const params = useSearchParams();
  const [state, formAction, pending] = useActionState(loginAction, initialFormState);
  const { errors, onSubmit } = useClientValidation(loginSchema, state.fieldErrors);

  const expired = params.get("expirado") === "1";
  const mfaOver = params.get("mfa") === "expirado";
  const next = params.get("next") ?? "";
  const email = state.values?.email ?? params.get("email") ?? "";

  return (
    <form action={formAction} onSubmit={onSubmit} noValidate className="flex flex-col gap-5">
      {state.message ? (
        <Alert tone="error">{state.message}</Alert>
      ) : mfaOver ? (
        <Alert tone="warning" title="A verificação em duas etapas foi encerrada.">
          O tempo acabou ou houve tentativas demais. Entre novamente.
        </Alert>
      ) : (
        expired && (
          <Alert tone="warning" title="Sua sessão expirou.">
            Entre novamente para continuar de onde parou.
          </Alert>
        )
      )}

      {/* Validado de novo no servidor (safeNext) para evitar open redirect. */}
      <input type="hidden" name="next" value={next} />

      <FormField id="email" label="E-mail:" error={errors.email} required>
        <Input name="email" type="email" autoComplete="username" defaultValue={email} />
      </FormField>

      <FormField
        id="password"
        label="Senha:"
        error={errors.password}
        required
        labelAction={<TextLink href="/esqueci-senha">Esqueci minha senha</TextLink>}
      >
        <PasswordInput name="password" autoComplete="current-password" />
      </FormField>

      <Button type="submit" pending={pending} pendingLabel="Entrando" fullWidth>
        Entrar
      </Button>
    </form>
  );
}
