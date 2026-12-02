import type { Metadata } from "next";
import { Suspense } from "react";

import { AuthCard } from "@/components/layout/auth-card";
import { CardTitle } from "@/components/ui/card";
import { Spinner } from "@/components/ui/spinner";
import { TextLink } from "@/components/ui/text-link";

import { LoginForm } from "./login-form";

export const metadata: Metadata = { title: "Entrar · Veriditi" };

export default function EntrarPage() {
  return (
    <AuthCard>
      <div className="mb-6 flex flex-col gap-1">
        <CardTitle as="h1">Entrar</CardTitle>
        <p className="text-body-sm">
          Ainda não tem conta?{" "}
          <TextLink href="/cadastro">Cadastre-se</TextLink>
        </p>
      </div>
      <Suspense fallback={<Spinner />}>
        <LoginForm />
      </Suspense>
    </AuthCard>
  );
}
