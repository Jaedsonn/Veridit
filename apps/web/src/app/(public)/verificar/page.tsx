import type { Metadata } from "next";

import { AuthCard, AuthHeader } from "@/components/layout/auth-card";
import { ShieldCheckIcon } from "@/components/ui/icons";
import { TextLink } from "@/components/ui/text-link";

import { VerifyForm } from "./verify-form";

export const metadata: Metadata = {
  title: "Verificar uma prova · Veriditi",
  description: "Confira se um arquivo é idêntico a uma prova registrada no Veriditi, sem enviá-lo.",
};

/** Pública, sem login (RF17): qualquer pessoa confere a integridade de uma prova pelo hash. */
export default function VerificarPage() {
  return (
    <AuthCard
      size="lg"
      footer={
        <>
          Quer registrar provas? <TextLink href="/cadastro">Crie uma conta</TextLink>
        </>
      }
    >
      <AuthHeader
        icon={<ShieldCheckIcon />}
        title="Verificar uma prova"
        description="Confira se um arquivo é idêntico ao que foi registrado no Veriditi. Qualquer alteração, por menor que seja, muda o hash."
      />
      <VerifyForm />
    </AuthCard>
  );
}
