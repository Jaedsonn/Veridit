import type { Metadata } from "next";

import { AuthCard } from "@/components/layout/auth-card";

import { ForgotPasswordForm } from "./forgot-form";

export const metadata: Metadata = { title: "Esqueci minha senha · Veriditi" };

export default function EsqueciSenhaPage() {
  return (
    <AuthCard>
      <ForgotPasswordForm />
    </AuthCard>
  );
}
