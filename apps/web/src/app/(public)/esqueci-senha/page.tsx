import type { Metadata } from "next";

import { AuthCard } from "@/components/layout/auth-card";
import { CardTitle } from "@/components/ui/card";
import { TextLink } from "@/components/ui/text-link";

import { ForgotPasswordForm } from "./forgot-form";

export const metadata: Metadata = { title: "Esqueci minha senha · Veriditi" };

export default function EsqueciSenhaPage() {
  return (
    <AuthCard>
      <div className="mb-6 flex flex-col gap-1">
        <CardTitle as="h1">Esqueci minha senha</CardTitle>
        <p className="text-body-sm">
          Informe o e-mail da sua conta e enviaremos um link para criar uma nova senha. Lembrou?{" "}
          <TextLink href="/entrar">Entrar</TextLink>
        </p>
      </div>
      <ForgotPasswordForm />
    </AuthCard>
  );
}
