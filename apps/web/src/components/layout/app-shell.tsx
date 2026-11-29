import Link from "next/link";
import { Suspense, type ReactNode } from "react";

import { Logo } from "@/components/brand/logo";
import { Spinner } from "@/components/ui/spinner";

import { NavLinks, NavList, type NavItem } from "./app-nav";

/**
 * Casca da área autenticada: sidebar azul-marinho em `md+` (sticky, 256px) que vira barra
 * no topo no celular, com o conteúdo sobre o canvas. `userMenu` é renderizado uma vez em
 * cada breakpoint e deve vir atrás de `<Suspense>` (lê a sessão).
 */
export function AppShell({
  items,
  userMenu,
  children,
}: {
  items: readonly NavItem[];
  userMenu: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="flex min-h-full flex-1 flex-col md:flex-row md:bg-brand">
      <a
        href="#conteudo"
        className="sr-only z-10 rounded-2 bg-surface-container-1 px-4 py-2 font-bold text-brand focus:not-sr-only focus:absolute focus:top-2 focus:left-2"
      >
        Ir para o conteúdo
      </a>
      <aside className="flex flex-col gap-4 bg-brand px-4 py-4 text-on-brand md:sticky md:top-0 md:h-dvh md:w-64 md:shrink-0 md:justify-between md:px-5 md:py-8">
        <div className="flex flex-col gap-4 md:gap-8">
          <div className="flex items-center justify-between gap-3">
            <Link href="/painel" className="rounded-2">
              <Logo tone="light" />
            </Link>
            <div className="md:hidden">
              <Suspense fallback={<Spinner className="text-on-brand" />}>{userMenu}</Suspense>
            </div>
          </div>
          <nav aria-label="Navegação principal" className="-mx-1 overflow-x-auto px-1 md:mx-0 md:overflow-visible md:px-0">
            <Suspense fallback={<NavList items={items} />}>
              <NavLinks items={items} />
            </Suspense>
          </nav>
        </div>
        <div className="hidden md:block">
          <Suspense fallback={<Spinner className="text-on-brand" />}>{userMenu}</Suspense>
        </div>
      </aside>
      <main id="conteudo" className="flex-1 bg-canvas px-4 py-6 sm:px-8 md:py-10">
        <div className="mx-auto w-full max-w-4xl">{children}</div>
      </main>
    </div>
  );
}
