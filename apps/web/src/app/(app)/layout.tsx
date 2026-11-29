import { AppShell } from "@/components/layout/app-shell";
import type { NavItem } from "@/components/layout/app-nav";
import { UserMenu } from "@/components/layout/user-menu";

import { logoutAction } from "./actions";

const NAV_ITEMS: NavItem[] = [
  { href: "/painel", label: "Painel" },
  { href: null, label: "Minhas provas" }, // Sprint 2 (#32)
  { href: "/creditos", label: "Créditos" },
  { href: "/perfil", label: "Perfil" },
];

/** Área autenticada: sidebar azul-marinho (no celular vira barra no topo). */
export default function AppLayout({ children }: LayoutProps<"/">) {
  return (
    <AppShell items={NAV_ITEMS} userMenu={<UserMenu logoutAction={logoutAction} />}>
      {children}
    </AppShell>
  );
}
