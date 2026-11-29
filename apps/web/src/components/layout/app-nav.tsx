"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/components/ui/cn";

/** Item do menu principal. Sem `href`, aparece desabilitado com o selo "em breve". */
export type NavItem = { label: string; href: string | null };

const itemBase = "flex min-h-11 shrink-0 items-center rounded-2 px-4 text-sm font-bold whitespace-nowrap";

/** Lista do menu; sem hook, serve também de fallback enquanto o caminho não é conhecido. */
export function NavList({ items, pathname }: { items: readonly NavItem[]; pathname?: string }) {
  return (
    <ul className="flex gap-1 md:flex-col">
      {items.map((item) => {
        if (!item.href) {
          return (
            <li key={item.label}>
              <span aria-disabled="true" className={cn(itemBase, "cursor-not-allowed gap-2 text-on-brand-muted/70")}>
                {item.label}
                <Badge>em breve</Badge>
              </span>
            </li>
          );
        }
        const active = pathname !== undefined && (pathname === item.href || pathname.startsWith(`${item.href}/`));
        return (
          <li key={item.href}>
            <Link
              href={item.href}
              aria-current={active ? "page" : undefined}
              className={cn(
                itemBase,
                active ? "bg-brand-strong text-on-brand" : "text-on-brand-muted hover:bg-brand-strong/60",
              )}
            >
              {item.label}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

/**
 * Destaca o item da página atual. Fica dentro de `<Suspense>` no layout: em rotas com
 * parâmetro (`/creditos/pedidos/[id]`) o caminho só é conhecido na requisição.
 */
export function NavLinks({ items }: { items: readonly NavItem[] }) {
  return <NavList items={items} pathname={usePathname()} />;
}
