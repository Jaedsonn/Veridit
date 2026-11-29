import type { Metadata } from "next";
import { Suspense } from "react";

import { Card, CardTitle } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { Spinner } from "@/components/ui/spinner";
import { getCurrentUser } from "@/lib/user";
import { oabKindLabel } from "@/lib/validation/oab";

import { PasswordForm } from "./password-form";
import { ProfileForm } from "./profile-form";

export const metadata: Metadata = { title: "Perfil · Veriditi" };

const dateFormat = new Intl.DateTimeFormat("pt-BR", { dateStyle: "long", timeZone: "America/Sao_Paulo" });

const USER_TYPE_LABELS = { common: "Pessoa", lawyer: "Advogado(a)" } as const;

async function ProfileDetails() {
  const user = await getCurrentUser();
  return (
    <div className="flex flex-col gap-6">
      <Card className="flex flex-col gap-5">
        <CardTitle>Dados da conta</CardTitle>
        <dl className="grid gap-4 sm:grid-cols-2">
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
        <div className="border-t border-border-1 pt-5">
          <ProfileForm name={user.name} />
        </div>
      </Card>

      <Card className="flex flex-col gap-5">
        <div className="flex flex-col gap-1">
          <CardTitle>Alterar senha</CardTitle>
          <p className="text-body-sm">
            Ao alterar a senha, as outras sessões abertas são encerradas.
          </p>
        </div>
        <PasswordForm />
      </Card>
    </div>
  );
}

export default function PerfilPage() {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader title="Perfil" description="Seus dados e a segurança da conta." />
      <Suspense fallback={<Spinner label="Carregando perfil" />}>
        <ProfileDetails />
      </Suspense>
    </div>
  );
}
