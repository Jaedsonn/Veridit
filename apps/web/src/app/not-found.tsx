import Link from "next/link";

import { Logo } from "@/components/brand/logo";
import { buttonClasses } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { SearchIcon } from "@/components/ui/icons";
import { ResultState } from "@/components/ui/result-state";

/** 404 fora da área logada (endereço inexistente). */
export default function NotFound() {
  return (
    <main className="relative isolate flex flex-1 flex-col items-center justify-center gap-8 bg-canvas px-4 py-10">
      <div aria-hidden="true" className="bg-auth-texture pointer-events-none absolute inset-x-0 top-0 -z-10 h-[32rem]" />
      <Logo size="lg" />
      <Card className="w-full max-w-md shadow-2">
        <p aria-hidden="true" className="mb-4 text-center font-mono text-sm font-bold tracking-widest text-on-surface-3">
          ERRO 404
        </p>
        <ResultState
          tone="info"
          icon={<SearchIcon />}
          titleAs="h1"
          title="Página não encontrada"
          actions={
            <Link href="/painel" className={buttonClasses("primary", true)}>
              Ir para o painel
            </Link>
          }
        >
          <p>O endereço não existe ou foi movido.</p>
        </ResultState>
      </Card>
    </main>
  );
}
