import type { Metadata } from "next";

import { AuthCard } from "@/components/layout/auth-card";
import { TextLink } from "@/components/ui/text-link";

import { ForgotPasswordForm } from "./forgot-form";

export const metadata: Metadata = { title: "Esqueci minha senha · Veriditi" };

export default function EsqueciSenhaPage() {
  return (
    <AuthCard
      footer={
        <>
          Lembrou a senha? <TextLink href="/entrar">Entrar</TextLink>
        </>
      }
    >
      <ForgotPasswordForm />
    </AuthCard>
  );
}
