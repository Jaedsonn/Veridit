import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { Suspense } from "react";

import { AuthCard } from "@/components/layout/auth-card";
import { Spinner } from "@/components/ui/spinner";
import { getMfaChallenge } from "@/lib/mfa";
import { getAccessToken, getRefreshToken } from "@/lib/session";
import { getCurrentUser } from "@/lib/user";

import { SetupWizard } from "./setup-wizard";

export const metadata: Metadata = { title: "Verificação em duas etapas · Veriditi" };

/**
 * Dois caminhos (#20): o 1º acesso, com o cookie do desafio de setup, e a sessão aberta sem
 * MFA, que o layout (app) manda para cá. O assistente fica sempre na mesma posição da árvore:
 * depois do confirm o Next renderiza a rota de novo (cookies mudaram) e o estado dele, com os
 * códigos de recuperação, precisa sobreviver.
 */
async function SetupGate() {
  const challenge = await getMfaChallenge();
  if (challenge?.kind === "setup") return <SetupWizard alreadyEnabled={false} />;

  if (!(await getAccessToken()) && !(await getRefreshToken())) redirect("/entrar");
  const user = await getCurrentUser();
  return <SetupWizard alreadyEnabled={user.mfa_enabled} />;
}

export default function ConfigurarMfaPage() {
  return (
    <AuthCard>
      <Suspense fallback={<Spinner />}>
        <SetupGate />
      </Suspense>
    </AuthCard>
  );
}
