import Link from "next/link";
import type { ReactNode } from "react";

import { Logo } from "@/components/brand/logo";
import { HashIcon, HistoryIcon, ShieldCheckIcon } from "@/components/ui/icons";

const HIGHLIGHTS = [
  { icon: HashIcon, text: "Integridade SHA-256" },
  { icon: HistoryIcon, text: "Trilha auditável" },
  { icon: ShieldCheckIcon, text: "Validade jurídica" },
];

/**
 * Telas de entrada: composição centralizada sobre o canvas, com textura geométrica sutil,
 * logo no topo e um rodapé discreto com as garantias da plataforma. A largura do card
 * é de cada página (`AuthCard`).
 */
export function AuthShell({ children }: { children: ReactNode }) {
  return (
    <div className="relative isolate flex min-h-full flex-1 flex-col bg-canvas">
      <div aria-hidden="true" className="bg-auth-texture pointer-events-none absolute inset-x-0 top-0 -z-10 h-[32rem]" />

      <header className="flex justify-center px-4 pt-10 pb-8 sm:pt-16">
        <Link href="/" className="rounded-2">
          <Logo size="lg" />
        </Link>
      </header>

      <main className="flex flex-1 flex-col items-center px-4 pb-8">{children}</main>

      <footer className="px-4 pb-10">
        <ul className="flex flex-wrap items-center justify-center gap-x-5 gap-y-2 text-body-sm">
          {HIGHLIGHTS.map(({ icon: Icon, text }) => (
            <li key={text} className="inline-flex items-center gap-1.5">
              <Icon className="size-4 text-on-surface-3" />
              {text}
            </li>
          ))}
        </ul>
      </footer>
    </div>
  );
}
