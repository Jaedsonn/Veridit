"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useId, type ReactNode } from "react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/components/ui/cn";

/** Item do menu principal. Sem `href`, aparece desabilitado com o selo "em breve". */
export type NavItem = { label: string; href: string | null; icon: ReactNode };
export type NavGroup = { label: string; items: NavItem[] };

function isActive(href: string, pathname: string) {
  return pathname === href || pathname.startsWith(`${href}/`);
}

const itemBase = "flex min-h-11 items-center gap-3 rounded-2 px-3 text-sm font-bold";

/** Lista do menu; sem `usePathname`, serve também de fallback enquanto o caminho não é conhecido. */
export function NavList({ groups, pathname }: { groups: readonly NavGroup[]; pathname?: string }) {
  // A lista aparece na sidebar e no menu gaveta: ids únicos por instância
  const baseId = useId();
  return (
    <div className="flex flex-col gap-6">
      {groups.map((group) => {
        const headingId = `${baseId}-${group.label.toLowerCase()}`;
        return (
          <div key={group.label} className="flex flex-col gap-1">
            <p id={headingId} className="px-3 pb-1 text-xs font-bold tracking-wider text-on-surface-3 uppercase">
              {group.label}
            </p>
            <ul aria-labelledby={headingId} className="flex flex-col gap-0.5">
              {group.items.map((item) => {
                if (!item.href) {
                  return (
                    <li key={item.label}>
                      <span aria-disabled="true" className={cn(itemBase, "cursor-not-allowed text-on-surface-3")}>
                        <span aria-hidden="true">{item.icon}</span>
                        <span className="flex-1 whitespace-nowrap">{item.label}</span>
                        <Badge className="px-2 text-[0.6875rem]">em breve</Badge>
                      </span>
                    </li>
                  );
                }
                const active = pathname !== undefined && isActive(item.href, pathname);
                return (
                  <li key={item.href}>
                    <Link
                      href={item.href}
                      aria-current={active ? "page" : undefined}
                      className={cn(
                        itemBase,
                        "transition-colors",
                        active
                          ? "bg-brand-soft text-brand-strong"
                          : "text-on-surface-2 hover:bg-surface-container-2 hover:text-on-surface-1",
                      )}
                    >
                      <span aria-hidden="true" className={active ? "text-brand" : "text-on-surface-3"}>
                        {item.icon}
                      </span>
                      {item.label}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </div>
  );
}

/**
 * Destaca o item da página atual. Fica dentro de `<Suspense>` no shell: em rotas com
 * parâmetro (`/creditos/pedidos/[id]`) o caminho só é conhecido na requisição.
 */
export function NavLinks({ groups }: { groups: readonly NavGroup[] }) {
  return <NavList groups={groups} pathname={usePathname()} />;
}

/** Contexto da seção na topbar ("Conta › Créditos"). Também fica atrás de `<Suspense>`. */
export function CurrentSection({ groups }: { groups: readonly NavGroup[] }) {
  const pathname = usePathname();
  for (const group of groups) {
    const item = group.items.find((i) => i.href && isActive(i.href, pathname));
    if (item) {
      return (
        <p className="flex min-w-0 items-center gap-2 text-sm">
          <span className="text-on-surface-3">{group.label}</span>
          <span aria-hidden="true" className="text-on-surface-3">
            ›
          </span>
          <span className="truncate font-bold text-on-surface-1">{item.label}</span>
        </p>
      );
    }
  }
  return null;
}
