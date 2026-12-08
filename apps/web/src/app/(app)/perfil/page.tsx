import type { Metadata } from "next";
import { Suspense } from "react";

import { Badge } from "@/components/ui/badge";
import { Card, CardHeader } from "@/components/ui/card";
import { LockIcon, ShieldCheckIcon, UserIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Spinner } from "@/components/ui/spinner";
import { getCurrentUser, type OabRegistration } from "@/lib/user";
import { oabBadge, oabKindLabel } from "@/lib/validation/oab";

import { OabRegistrationForm } from "./oab-registration-form";
import { PasswordForm } from "./password-form";
import { ProfileForm } from "./profile-form";

export const metadata: Metadata = { title: "Perfil · Veriditi" };

const dateFormat = new Intl.DateTimeFormat("pt-BR", { dateStyle: "long", timeZone: "America/Sao_Paulo" });

const USER_TYPE_LABELS = { common: "Pessoa física", lawyer: "Advogado(a)" } as const;

function OabCard({ registrations }: { registrations: OabRegistration[] }) {
  return (
    <Card aria-labelledby="oab-title" className="flex flex-col gap-6">
      <CardHeader
        titleId="oab-title"
        title="Inscrições na OAB"
        icon={<ShieldCheckIcon />}
        description="Nossa equipe confere cada inscrição na consulta pública do Cadastro Nacional dos Advogados. Para mudar a principal de seccional, peça a transferência ao suporte."
        divider
      />
      <ul className="flex flex-col gap-3">
        {registrations.map((reg) => {
          const badge = oabBadge(reg);
          return (
            <li
              key={reg.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-3 bg-surface-container-2 p-4"
            >
              <span className="font-medium">
                {reg.number}/{reg.uf} · {oabKindLabel(reg.kind)}
              </span>
              <Badge variant={badge.variant}>{badge.label}</Badge>
            </li>
          );
        })}
      </ul>
      <OabRegistrationForm />
    </Card>
  );
}

async function ProfileDetails() {
  const user = await getCurrentUser();
  return (
    <div className="flex max-w-4xl flex-col gap-6">
      <Card aria-labelledby="dados-title" className="flex flex-col gap-6">
        <CardHeader
          titleId="dados-title"
          title="Dados da conta"
          icon={<UserIcon />}
          description="O e-mail, o CPF e a inscrição na OAB não podem ser alterados por aqui."
          divider
        />
        <dl className="grid gap-x-6 gap-y-4 rounded-3 bg-surface-container-2 p-4 sm:grid-cols-2 sm:p-5">
          <div className="flex min-w-0 flex-col gap-1">
            <dt className="label-mono">E-mail:</dt>
            <dd className="break-words font-medium">{user.email}</dd>
          </div>
          <div className="flex flex-col gap-1">
            <dt className="label-mono">Cadastro em:</dt>
            <dd className="font-medium">{dateFormat.format(new Date(user.created_at))}</dd>
          </div>
          <div className="flex flex-col gap-1">
            <dt className="label-mono">Tipo de conta:</dt>
            <dd className="font-medium">{USER_TYPE_LABELS[user.user_type]}</dd>
          </div>
          <div className="flex flex-col gap-1">
            <dt className="label-mono">CPF:</dt>
            <dd className="font-mono font-medium">{user.cpf_masked}</dd>
          </div>
        </dl>
        <ProfileForm name={user.name} />
      </Card>

      {user.user_type === "lawyer" && <OabCard registrations={user.oab_registrations} />}

      <Card aria-labelledby="senha-title" className="flex flex-col gap-6">
        <CardHeader
          titleId="senha-title"
          title="Alterar senha"
          icon={<LockIcon />}
          description="Ao alterar a senha, as outras sessões abertas são encerradas."
          divider
        />
        <PasswordForm />
      </Card>
    </div>
  );
}

export default function PerfilPage() {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader title="Perfil" description="Seus dados e a segurança da conta." />
      <Suspense fallback={<Spinner label="Carregando perfil" />}>
        <ProfileDetails />
      </Suspense>
    </div>
  );
}
