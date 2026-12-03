import type { Metadata } from "next";
import { Suspense } from "react";

import { AuthCard, AuthHeader } from "@/components/layout/auth-card";
import { Spinner } from "@/components/ui/spinner";
import { TextLink } from "@/components/ui/text-link";

import { LoginForm } from "./login-form";

export const metadata: Metadata = { title: "Entrar · Veriditi" };

export default function EntrarPage() {
  return (
    <AuthCard
      footer={
        <>
          Ainda não tem conta? <TextLink href="/cadastro">Cadastre-se</TextLink>
        </>
      }
    >
      <AuthHeader title="Entrar" description="Acesse sua conta para registrar e consultar suas provas." />
      <Suspense fallback={<Spinner />}>
        <LoginForm />
      </Suspense>
    </AuthCard>
  );
}
