import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Suspense } from "react";

import { Card, CardHeader } from "@/components/ui/card";
import { UsersIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Skeleton } from "@/components/ui/skeleton";
import { getMembers, getOrganization } from "@/lib/organizations";
import { can } from "@/lib/permissions";

import { AddMemberForm } from "./add-member-form";
import { LeaveOrganization } from "./leave-organization";
import { MembersTable } from "./members-table";

export const metadata: Metadata = { title: "Membros · Veriditi" };

async function MembersSection({ organizationId }: { organizationId: number }) {
  const [organization, members] = await Promise.all([
    getOrganization(organizationId),
    getMembers(organizationId),
  ]);
  const canManage = can(organization.role, "members:manage");

  return (
    <div className="flex flex-col gap-8">
      <Card aria-labelledby="membros-title" className="flex flex-col gap-6">
        <CardHeader
          titleId="membros-title"
          title={organization.trade_name ?? organization.legal_name}
          icon={<UsersIcon />}
          description={`${members.length} ${members.length === 1 ? "membro" : "membros"}`}
          divider
        />
        <MembersTable organizationId={organizationId} members={members} canManage={canManage} />
      </Card>

      <Card aria-labelledby="sair-title" className="flex flex-col gap-4">
        <CardHeader
          titleId="sair-title"
          title="Sair da organização"
          description="Você deixa de ver os créditos e as provas desta organização. Sua conta pessoal não muda."
          divider
        />
        <LeaveOrganization organizationId={organizationId} name={organization.trade_name ?? organization.legal_name} />
      </Card>

      {canManage && (
        <Card aria-labelledby="adicionar-title" className="flex flex-col gap-6">
          <CardHeader titleId="adicionar-title" title="Adicionar membro" divider />
          <AddMemberForm organizationId={organizationId} />
        </Card>
      )}
    </div>
  );
}

export default async function MembrosPage({ params }: PageProps<"/organizacoes/[id]/membros">) {
  const { id } = await params;
  const organizationId = Number(id);
  if (!Number.isInteger(organizationId) || organizationId < 1) notFound();

  return (
    <div className="flex flex-col gap-8">
      <PageHeader title="Membros" back={{ href: "/organizacoes", label: "Voltar para organizações" }} />
      <Suspense fallback={<Skeleton className="h-72 rounded-4" />}>
        <MembersSection organizationId={organizationId} />
      </Suspense>
    </div>
  );
}
