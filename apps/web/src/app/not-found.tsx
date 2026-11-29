import Link from "next/link";

import { buttonClasses } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";

/** 404 fora da área logada (endereço inexistente). */
export default function NotFound() {
  return (
    <main className="flex flex-1 items-center justify-center bg-canvas px-4 py-10">
      <div className="w-full max-w-md">
        <EmptyState
          title="Página não encontrada"
          description="O endereço não existe ou foi movido."
          action={
            <Link href="/painel" className={buttonClasses("primary")}>
              Ir para o painel
            </Link>
          }
        />
      </div>
    </main>
  );
}
