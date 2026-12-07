import type { Metadata } from "next";
import { Suspense } from "react";

import { AuthCard } from "@/components/layout/auth-card";
import { Spinner } from "@/components/ui/spinner";

import { VerifyEmailForm } from "./verify-form";

export const metadata: Metadata = { title: "Verificar e-mail · Veriditi" };

export default function VerificarEmailPage() {
  return (
    <AuthCard>
      {/* O formulário lê ?email= da URL: fica atrás de Suspense (Cache Components). */}
      <Suspense fallback={<Spinner />}>
        <VerifyEmailForm />
      </Suspense>
    </AuthCard>
  );
}
