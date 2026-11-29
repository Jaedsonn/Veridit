"use client";

import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

export default function AppError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <div className="flex flex-col items-start gap-4">
      <Alert tone="error" title="Não foi possível carregar esta página.">
        O serviço pode estar indisponível no momento. Tente novamente em instantes.
        {error.digest && (
          <p className="mt-2 text-xs">
            Código do erro: <span className="font-mono">{error.digest}</span>
          </p>
        )}
      </Alert>
      <Button onClick={reset}>Tentar novamente</Button>
    </div>
  );
}
