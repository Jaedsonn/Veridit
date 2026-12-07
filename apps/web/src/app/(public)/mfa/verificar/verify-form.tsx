"use client";

import { useActionState, useState, type ReactNode } from "react";

import { useClientValidation } from "@/components/forms/use-client-validation";
import { AuthHeader } from "@/components/layout/auth-card";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { FormField } from "@/components/ui/form-field";
import { LockIcon, MailIcon, ShieldCheckIcon } from "@/components/ui/icons";
import { Input } from "@/components/ui/input";
import { OtpInput } from "@/components/ui/otp-input";
import { TextLink } from "@/components/ui/text-link";
import { initialFormState } from "@/lib/form-state";
import type { MfaMethod } from "@/lib/mfa-challenge";
import { mfaVerifySchema } from "@/lib/validation/auth";

import { sendEmailCodeAction, verifyMfaAction } from "./actions";

const COPY: Record<MfaMethod, { title: string; description: string; icon: ReactNode }> = {
  totp: {
    title: "Verificação em duas etapas",
    description: "Digite o código de 6 dígitos que aparece no seu app autenticador.",
    icon: <ShieldCheckIcon />,
  },
  email: {
    title: "Código por e-mail",
    description: "Digite o código de 6 dígitos que enviamos para o seu e-mail.",
    icon: <MailIcon />,
  },
  recovery_code: {
    title: "Código de recuperação",
    description: "Use um dos códigos que você guardou ao ativar a verificação. Cada um vale uma vez.",
    icon: <LockIcon />,
  },
};

export function VerifyMfaForm() {
  const [method, setMethod] = useState<MfaMethod>("totp");
  const [state, verify, verifying] = useActionState(verifyMfaAction, initialFormState);
  const [emailState, sendEmail, sending] = useActionState(sendEmailCodeAction, initialFormState);
  const { errors, onSubmit } = useClientValidation(mfaVerifySchema, state.fieldErrors);

  // O código por e-mail saiu: a tela passa a pedir esse código
  const [handledEmail, setHandledEmail] = useState(emailState);
  if (emailState !== handledEmail) {
    setHandledEmail(emailState);
    if (emailState.status === "success") setMethod("email");
  }

  const copy = COPY[method];
  // O erro do servidor só vale para o método em que foi gerado
  const serverError = state.status === "error" && state.meta?.method === method ? state.message : undefined;

  return (
    <div className="flex flex-col gap-6">
      <AuthHeader icon={copy.icon} title={copy.title} description={copy.description} />

      {serverError && <Alert tone="error">{serverError}</Alert>}
      {method === "email" && emailState.message && (
        <Alert tone={emailState.status === "error" ? "error" : "success"}>{emailState.message}</Alert>
      )}

      {/* `key`: trocar de método limpa o que foi digitado */}
      <form key={method} action={verify} onSubmit={onSubmit} noValidate className="flex flex-col gap-5">
        <input type="hidden" name="method" value={method} />
        {method === "recovery_code" ? (
          <FormField id="code" label="Código de recuperação:" error={errors.code} required>
            <Input
              name="code"
              autoComplete="off"
              autoCapitalize="characters"
              spellCheck={false}
              placeholder="XXXX-XXXX"
              maxLength={20}
              className="font-mono uppercase tracking-wider"
            />
          </FormField>
        ) : (
          <div className="flex flex-col gap-1.5">
            <OtpInput
              name="code"
              align="center"
              label={method === "email" ? "Código do e-mail" : "Código do app autenticador"}
              invalid={Boolean(errors.code) || Boolean(serverError)}
              describedBy={errors.code ? "code-error" : undefined}
            />
            {errors.code && (
              <p id="code-error" role="alert" className="text-center text-sm font-medium text-error">
                {errors.code}
              </p>
            )}
          </div>
        )}

        <Button type="submit" pending={verifying} pendingLabel="Verificando" fullWidth>
          Entrar
        </Button>
      </form>

      <div className="flex flex-col items-center gap-2 border-t border-border-1 pt-5 text-sm">
        <p className="text-body-sm">Sem acesso ao app?</p>
        <form action={sendEmail}>
          <Button type="submit" variant="ghost" pending={sending} pendingLabel="Enviando">
            {method === "email" ? "Enviar outro código" : "Receber código por e-mail"}
          </Button>
        </form>
        {method !== "recovery_code" && (
          <Button variant="ghost" onClick={() => setMethod("recovery_code")}>
            Usar código de recuperação
          </Button>
        )}
        {method !== "totp" && (
          <Button variant="ghost" onClick={() => setMethod("totp")}>
            Usar o app autenticador
          </Button>
        )}
        <TextLink href="/entrar">Voltar ao login</TextLink>
      </div>
    </div>
  );
}
