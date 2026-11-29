import type { Metadata } from "next";
import { Suspense } from "react";

import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { Button, buttonClasses } from "@/components/ui/button";
import { Card, CardTitle } from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader } from "@/components/ui/page-header";
import { Spinner } from "@/components/ui/spinner";
import { getBalance } from "@/lib/credits";
import { creditsLabel } from "@/lib/money";
import { getCurrentUser } from "@/lib/user";

export const metadata: Metadata = { title: "Painel · Veriditi" };

async function Greeting() {
  const user = await getCurrentUser();
  const first = user.name.trim().split(/\s+/)[0];
  return <>Olá, {first}!</>;
}

async function CreditBalance() {
  const balance = await getBalance();
  if (balance === null) {
    return <p className="text-body-sm">Saldo indisponível no momento.</p>;
  }
  return (
    <p className="text-metric">
      {creditsLabel(balance)}
      <span className="sr-only"> disponíveis</span>
    </p>
  );
}

export default function PainelPage() {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title={
          <Suspense fallback="Olá!">
            <Greeting />
          </Suspense>
        }
        description="Bem-vindo(a) ao Veriditi."
      />

      <div className="grid gap-4 sm:grid-cols-2">
        <Card aria-labelledby="creditos-title" className="flex flex-col gap-3">
          <CardTitle id="creditos-title">Créditos</CardTitle>
          <Suspense fallback={<Spinner label="Carregando saldo" />}>
            <CreditBalance />
          </Suspense>
          <p className="text-body-sm">Cada registro de ocorrência usa créditos da sua carteira.</p>
          <div className="mt-auto flex flex-wrap gap-3">
            <Link href="/creditos" className={buttonClasses("primary")}>
              Comprar créditos
            </Link>
            <Link href="/creditos/extrato" className={buttonClasses("secondary")}>
              Extrato
            </Link>
          </div>
        </Card>

        <Card aria-labelledby="provas-title" className="flex flex-col gap-3">
          <div className="flex items-center justify-between gap-2">
            <CardTitle id="provas-title">Minhas provas</CardTitle>
            <Badge>em breve</Badge>
          </div>
          <EmptyState
            titleAs="h3"
            title="Nenhuma prova ainda"
            description="Suas capturas e gravações aparecerão aqui."
          />
          <Button disabled>Iniciar uma gravação</Button>
        </Card>
      </div>
    </div>
  );
}
