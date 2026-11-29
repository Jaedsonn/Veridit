import Link from "next/link";

import { buttonClasses } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";

export default function AppNotFound() {
  return (
    <EmptyState
      title="Página não encontrada"
      description="O endereço não existe ou o item foi removido."
      action={
        <Link href="/painel" className={buttonClasses("primary")}>
          Ir para o painel
        </Link>
      }
    />
  );
}
