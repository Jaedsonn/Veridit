import type { NavGroup } from "@/components/layout/app-nav";
import { AppShell } from "@/components/layout/app-shell";
import { CoinsIcon, FileCheckIcon, HomeIcon, UserIcon } from "@/components/ui/icons";

const NAV_GROUPS: NavGroup[] = [
  {
    label: "Plataforma",
    items: [
      { href: "/painel", label: "Painel", icon: <HomeIcon /> },
      { href: null, label: "Minhas provas", icon: <FileCheckIcon /> }, // Sprint 2 (#32)
    ],
  },
  {
    label: "Conta",
    items: [
      { href: "/creditos", label: "Créditos", icon: <CoinsIcon /> },
      { href: "/perfil", label: "Perfil", icon: <UserIcon /> },
    ],
  },
];

/** Área autenticada: sidebar clara no desktop, topbar com saldo e menu gaveta no celular. */
export default function AppLayout({ children }: LayoutProps<"/">) {
  return <AppShell groups={NAV_GROUPS}>{children}</AppShell>;
}
