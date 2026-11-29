import type { Metadata } from "next";
import { Card, CardTitle } from "@/components/ui/card";
import { TextLink } from "@/components/ui/text-link";

import { RegisterForm } from "./register-form";

export const metadata: Metadata = { title: "Criar conta · Veriditi" };

export default function CadastroPage() {
  return (
    <Card>
      <div className="mb-6 flex flex-col gap-1">
        <CardTitle as="h1">Criar conta</CardTitle>
        <p className="text-body-sm">
          Já tem conta?{" "}
          <TextLink href="/entrar">Entrar</TextLink>
        </p>
      </div>
      <RegisterForm />
    </Card>
  );
}
