import Link from "next/link";

import { buttonClasses } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { SearchIcon } from "@/components/ui/icons";
import { ResultState } from "@/components/ui/result-state";

/** 404 dentro da área logada (ex.: pedido de outra pessoa, pacote inexistente). */
export default function AppNotFound() {
  return (
    <Card className="mx-auto w-full max-w-xl">
      <ResultState
        tone="info"
        icon={<SearchIcon />}
        title="Página não encontrada"
        actions={
          <Link href="/painel" className={buttonClasses("primary")}>
            Ir para o painel
          </Link>
        }
      >
        <p>O endereço não existe ou o item foi removido.</p>
      </ResultState>
    </Card>
  );
}
