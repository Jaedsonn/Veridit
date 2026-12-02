import Link from "next/link";
import { Suspense, type ReactNode } from "react";

import { Logo } from "@/components/brand/logo";

import { CurrentSection, NavLinks, NavList, type NavGroup } from "./app-nav";
import { CreditsPill, CreditsPillFallback } from "./credits-pill";
import { MobileNav } from "./mobile-nav";
import { UserMenu, UserMenuFallback } from "./user-menu";

/**
 * Casca da área autenticada.
 * - `md+`: sidebar branca fixa de 256px (logo, grupos de navegação, cartão do usuário).
 * - Topbar sticky de 64px, translúcida: seção atual à esquerda e atalho de saldo à direita;
 *   no celular, botão do menu gaveta + logo + saldo.
 * - Conteúdo em `max-w-6xl` sobre o canvas.
 * Tudo o que lê sessão, saldo ou caminho fica atrás de `<Suspense>` (Cache Components).
 */
export function AppShell({ groups, children }: { groups: readonly NavGroup[]; children: ReactNode }) {
  const userMenu = (
    <Suspense fallback={<UserMenuFallback />}>
      <UserMenu />
    </Suspense>
  );

  return (
    <div className="flex min-h-full flex-1">
      <a
        href="#conteudo"
        className="sr-only z-50 rounded-2 bg-surface-container-1 px-4 py-2 font-bold text-brand shadow-2 focus:not-sr-only focus:fixed focus:top-3 focus:left-3"
      >
        Ir para o conteúdo
      </a>

      <aside className="sticky top-0 hidden h-dvh w-64 shrink-0 flex-col border-r border-border-1 bg-surface-container-1 md:flex">
        <div className="flex h-16 shrink-0 items-center border-b border-border-1 px-5">
          <Link href="/painel" className="rounded-2">
            <Logo size="sm" />
          </Link>
        </div>
        <nav aria-label="Navegação principal" className="flex-1 overflow-y-auto px-3 py-6">
          <Suspense fallback={<NavList groups={groups} />}>
            <NavLinks groups={groups} />
          </Suspense>
        </nav>
        <div className="shrink-0 border-t border-border-1 p-3">{userMenu}</div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-16 shrink-0 items-center justify-between gap-3 border-b border-border-1 bg-surface-container-1/80 px-4 backdrop-blur supports-[backdrop-filter]:bg-surface-container-1/70 sm:px-8">
          <div className="flex min-w-0 items-center gap-2 md:hidden">
            <MobileNav groups={groups} userMenu={userMenu} />
            <Link href="/painel" className="rounded-2">
              <Logo size="sm" />
            </Link>
          </div>
          <div className="hidden min-w-0 md:block">
            <Suspense fallback={null}>
              <CurrentSection groups={groups} />
            </Suspense>
          </div>
          <Suspense fallback={<CreditsPillFallback />}>
            <CreditsPill />
          </Suspense>
        </header>

        <main id="conteudo" tabIndex={-1} className="flex-1 px-4 py-8 focus:outline-none sm:px-8">
          <div className="mx-auto w-full max-w-6xl">{children}</div>
        </main>
      </div>
    </div>
  );
}
