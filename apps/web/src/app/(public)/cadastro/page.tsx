import type { Metadata } from "next";

import { AuthCard, AuthHeader } from "@/components/layout/auth-card";
import { TextLink } from "@/components/ui/text-link";

import { RegisterForm } from "./register-form";

export const metadata: Metadata = { title: "Criar conta · Veriditi" };

export default function CadastroPage() {
  return (
    <AuthCard
      size="lg"
      footer={
        <>
          Já tem conta? <TextLink href="/entrar">Entrar</TextLink>
        </>
      }
    >
      <AuthHeader
        title="Criar conta"
        description="Em poucos passos você começa a registrar provas digitais com valor probatório."
      />
      <RegisterForm />
    </AuthCard>
  );
}
