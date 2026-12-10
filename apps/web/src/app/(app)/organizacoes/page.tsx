import type { Metadata } from "next";
import Link from "next/link";
import { Suspense } from "react";

import { Badge } from "@/components/ui/badge";
import { Card, CardHeader } from "@/components/ui/card";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { EmptyState } from "@/components/ui/empty-state";
import { BuildingIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Spinner } from "@/components/ui/spinner";
import { getOrganizations, type Organization } from "@/lib/organizations";
import { formatCnpjInput } from "@/lib/validation/cnpj";

import { CreateOrganizationForm } from "./create-organization-form";

export const metadata: Metadata = { title: "Organizações · Veriditi" };

const ROLE_LABELS: Record<Organization["role"], string> = { admin: "Admin", member: "Membro" };

const COLUMNS: DataTableColumn<Organization>[] = [
  {
    key: "name",
    header: "Organização",
    cell: (o) => (
      <Link href={`/organizacoes/${o.id}/membros`} className="font-medium text-brand-strong hover:underline">
        {o.trade_name ?? o.legal_name}
      </Link>
    ),
  },
  { key: "cnpj", header: "CNPJ", cell: (o) => <span className="font-mono">{formatCnpjInput(o.cnpj)}</span> },
  { key: "role", header: "Papel", cell: (o) => <Badge variant="neutral">{ROLE_LABELS[o.role]}</Badge> },
];

async function OrganizationsList() {
  const organizations = await getOrganizations();
  if (organizations.length === 0) {
    return (
      <EmptyState
        icon={<BuildingIcon />}
        title="Nenhuma organização ainda"
        description="Crie uma organização para compartilhar créditos e provas com sua equipe."
      />
    );
  }
  return (
    <DataTable
      caption="Organizações de que você é membro"
      columns={COLUMNS}
      rows={organizations}
      getRowKey={(o) => String(o.id)}
    />
  );
}

export default function OrganizacoesPage() {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader title="Organizações" description="Organizações de que você é membro, com o papel em cada uma." />
      <Suspense fallback={<Spinner label="Carregando organizações" />}>
        <OrganizationsList />
      </Suspense>
      <Card aria-labelledby="criar-title" className="flex flex-col gap-6">
        <CardHeader
          titleId="criar-title"
          title="Criar organização"
          icon={<BuildingIcon />}
          description="Cadastre o CNPJ e a razão social. Você se torna administrador automaticamente."
          divider
        />
        <CreateOrganizationForm />
      </Card>
    </div>
  );
}
