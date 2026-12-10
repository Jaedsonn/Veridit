import { redirect } from "next/navigation";
import { Suspense } from "react";

import type { NavGroup } from "@/components/layout/app-nav";
import { AppShell } from "@/components/layout/app-shell";
import { BuildingIcon, CoinsIcon, FileCheckIcon, HistoryIcon, HomeIcon, UserIcon } from "@/components/ui/icons";
import { getCurrentUser } from "@/lib/user";

const NAV_GROUPS: NavGroup[] = [
  {
    label: "Plataforma",
    items: [
      { href: "/painel", label: "Painel", icon: <HomeIcon /> },
      { href: "/provas", label: "Minhas provas", icon: <FileCheckIcon /> },
    ],
  },
  {
    label: "Conta",
    items: [
      { href: "/creditos", label: "Créditos", icon: <CoinsIcon /> },
      { href: "/organizacoes", label: "Organizações", icon: <BuildingIcon /> },
      { href: "/atividades", label: "Atividades", icon: <HistoryIcon /> },
      { href: "/perfil", label: "Perfil", icon: <UserIcon /> },
    ],
  },
];

/**
 * MFA obrigatório (RF04, #20): sessão sem o 2º fator configurado vai para /mfa/configurar.
 * Só acontece com sessões abertas enquanto o auth estava com MFA_ENFORCED=false.
 */
async function MfaGuard() {
  const user = await getCurrentUser();
  if (!user.mfa_enabled) redirect("/mfa/configurar");
  return null;
}

/** Área autenticada: sidebar clara no desktop, topbar com saldo e menu gaveta no celular. */
export default function AppLayout({ children }: LayoutProps<"/">) {
  return (
    <AppShell groups={NAV_GROUPS}>
      <Suspense fallback={null}>
        <MfaGuard />
      </Suspense>
      {children}
    </AppShell>
  );
}
