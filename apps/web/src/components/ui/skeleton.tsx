import { cn } from "./cn";

/**
 * Bloco de carregamento no formato do conteúdo que vai chegar. Decorativo: quem usa
 * anuncia o carregamento uma vez (ex.: `<Spinner>` só para leitores de tela).
 * A animação some com `prefers-reduced-motion`.
 */
export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("rounded-2 bg-surface-container-3 motion-safe:animate-pulse", className)} />;
}
