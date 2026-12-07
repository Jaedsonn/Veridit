import type { Metadata } from "next";
import { Suspense } from "react";

import { Card, CardHeader } from "@/components/ui/card";
import { LockIcon, UserIcon } from "@/components/ui/icons";
import { PageHeader } from "@/components/ui/page-header";
import { Spinner } from "@/components/ui/spinner";
import { getCurrentUser } from "@/lib/user";
import { oabKindLabel } from "@/lib/validation/oab";

import { PasswordForm } from "./password-form";
import { ProfileForm } from "./profile-form";

export const metadata: Metadata = { title: "Perfil · Veriditi" };

const dateFormat = new Intl.DateTimeFormat("pt-BR", { dateStyle: "long", timeZone: "America/Sao_Paulo" });

const USER_TYPE_LABELS = { common: "Pessoa física", lawyer: "Advogado(a)" } as const;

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
          {user.oab && (
            <div className="flex flex-col gap-1 sm:col-span-2">
              <dt className="label-mono">Inscrição na OAB:</dt>
              <dd className="font-medium">
                {user.oab.number}/{user.oab.uf} · {oabKindLabel(user.oab.kind)}
              </dd>
              <dd className="text-body-sm">
                Informada no cadastro; ainda não conferimos a inscrição no Cadastro Nacional dos Advogados.
              </dd>
            </div>
          )}
        </dl>
        <ProfileForm name={user.name} />
      </Card>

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
