import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";

import { AuthCard } from "@/components/layout/auth-card";
import { Spinner } from "@/components/ui/spinner";
import { getMfaChallenge } from "@/lib/mfa";

import { VerifyMfaForm } from "./verify-form";

export const metadata: Metadata = { title: "Verificação em duas etapas · Veriditi" };

async function VerifyGate() {
  // Sem o cookie do desafio (expirou em 5 min ou entrou direto pela URL): volta ao login
  const challenge = await getMfaChallenge();
  if (challenge?.kind !== "verify") redirect("/entrar");
  return <VerifyMfaForm />;
}

export default function VerificarMfaPage() {
  return (
    <AuthCard>
      <Suspense fallback={<Spinner />}>
        <VerifyGate />
      </Suspense>
    </AuthCard>
  );
}
