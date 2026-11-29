import Link from "next/link";
import type { ReactNode } from "react";

import { Logo } from "@/components/brand/logo";

const HIGHLIGHTS = [
  "Registro de auditoria de cada ação",
  "Verificação de integridade por hash",
  "Acesso protegido por verificação de e-mail",
];

/** Telas de entrada: tela dividida, com a coluna da marca à esquerda e o formulário à direita. */
export function AuthShell({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-full flex-1 flex-col md:flex-row">
      <aside className="flex flex-col gap-6 bg-brand px-4 py-6 text-on-brand sm:px-8 md:w-2/5 md:max-w-md md:justify-between md:py-12 lg:px-12">
        <div className="flex flex-col gap-4">
          <Link href="/" className="w-fit rounded-2">
            <Logo tone="light" className="text-3xl md:text-4xl" />
          </Link>
          <p className="hidden max-w-sm text-lg leading-relaxed text-on-brand-muted md:block">
            Coleta, autenticação e preservação de provas digitais com valor probatório.
          </p>
        </div>
        <ul className="hidden flex-col gap-3 text-sm text-on-brand-muted md:flex">
          {HIGHLIGHTS.map((text) => (
            <li key={text}>{text}</li>
          ))}
        </ul>
      </aside>
      <main className="flex flex-1 items-start justify-center bg-canvas px-4 py-8 sm:px-8 md:items-center md:py-12">
        <div className="w-full max-w-md">{children}</div>
      </main>
    </div>
  );
}
