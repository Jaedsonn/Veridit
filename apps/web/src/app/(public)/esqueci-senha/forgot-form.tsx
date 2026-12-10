"use client";

import Link from "next/link";
import { useActionState } from "react";

import { useClientValidation } from "@/components/forms/use-client-validation";
import { AuthHeader } from "@/components/layout/auth-card";
import { Alert } from "@/components/ui/alert";
import { Button, buttonClasses } from "@/components/ui/button";
import { CardFooter } from "@/components/ui/card";
import { FormField } from "@/components/ui/form-field";
import { LockIcon, MailIcon } from "@/components/ui/icons";
import { Input } from "@/components/ui/input";
import { ResultState } from "@/components/ui/result-state";
import { TextLink } from "@/components/ui/text-link";
import { initialFormState } from "@/lib/form-state";
import { forgotPasswordSchema } from "@/lib/validation/auth";

import { forgotPasswordAction } from "./actions";

export function ForgotPasswordForm() {
  const [state, formAction, pending] = useActionState(forgotPasswordAction, initialFormState);
  const { errors, onSubmit } = useClientValidation(forgotPasswordSchema, state.fieldErrors);

  if (state.status === "success") {
    return (
      // Mensagem neutra: não revela se o e-mail tem conta (#19).
      <ResultState
        tone="info"
        icon={<MailIcon />}
        titleAs="h1"
        title="Pedido recebido"
        actions={
          <Link href="/entrar" className={buttonClasses("secondary", true)}>
            Voltar para o login
          </Link>
        }
      >
        <p role="status">
          Se existir uma conta com este e-mail, enviaremos um link para redefinir a senha. Ele vale por 30
          minutos e só pode ser usado uma vez.
        </p>
      </ResultState>
    );
  }

  return (
    <>
      <AuthHeader
        icon={<LockIcon />}
        title="Esqueci minha senha"
        description="Informe o e-mail da sua conta e enviaremos um link para criar uma nova senha."
      />
      <form action={formAction} onSubmit={onSubmit} noValidate className="flex flex-col gap-5">
        {state.message && <Alert tone="error">{state.message}</Alert>}

        <FormField id="email" label="E-mail:" error={errors.email} required>
          <Input name="email" type="email" autoComplete="email" defaultValue={state.values?.email} />
        </FormField>

        <Button type="submit" pending={pending} fullWidth>
          Enviar link
        </Button>
      </form>
      <CardFooter className="mt-6 text-center">
        Lembrou a senha? <TextLink href="/entrar">Entrar</TextLink>
      </CardFooter>
    </>
  );
}
