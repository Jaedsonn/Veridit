"use client";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { RefreshIcon } from "@/components/ui/icons";
import { ResultState } from "@/components/ui/result-state";

/**
 * Erro ao carregar uma página da área logada (ex.: um serviço fora do ar, RNF02).
 * `retry` (Next 16) busca os dados de novo e re-renderiza o trecho que falhou.
 */
export default function AppError({ error, retry }: { error: Error & { digest?: string }; retry: () => void }) {
  return (
    <Card className="mx-auto w-full max-w-xl">
      <ResultState
        tone="error"
        title="Não foi possível carregar esta página"
        actions={
          <Button onClick={() => retry()}>
            <RefreshIcon className="size-4" />
            Tentar novamente
          </Button>
        }
      >
        <p>O serviço pode estar indisponível no momento. Tente novamente em instantes.</p>
        {error.digest && (
          <p className="mt-2 text-xs">
            Código do erro: <span className="font-mono">{error.digest}</span>
          </p>
        )}
      </ResultState>
    </Card>
  );
}
