import { cn } from "./cn";

export type Step = { id: string; label: string };

/**
 * Indicador de etapas (padrão Path do SLDS). `current` é a posição, a partir de 1, da etapa
 * em andamento: as anteriores ficam `complete` e as seguintes `incomplete`. No celular os
 * nomes ficam escondidos (só os círculos cabem) e um resumo textual aparece abaixo da
 * trilha. A etapa atual leva `aria-current="step"`.
 */
export function Stepper({
  steps,
  current,
  label = "Etapas",
}: {
  steps: Step[];
  current: number;
  label?: string;
}) {
  const currentStep = steps[current - 1];
  return (
    <nav aria-label={label}>
      <ol className="flex items-center">
        {steps.map((step, i) => {
          const position = i + 1;
          const state = position < current ? "complete" : position === current ? "current" : "incomplete";
          return (
            <li
              key={step.id}
              aria-current={state === "current" ? "step" : undefined}
              className={cn("flex min-w-0 items-center", i < steps.length - 1 && "flex-1")}
            >
              <span className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className={cn(
                    "flex size-8 shrink-0 items-center justify-center rounded-full border-2 text-sm font-bold",
                    state === "incomplete"
                      ? "border-border-2 bg-surface-container-1 text-on-surface-2"
                      : "border-brand bg-brand text-on-brand",
                  )}
                >
                  {state === "complete" ? (
                    <svg viewBox="0 0 20 20" className="size-4" fill="none" stroke="currentColor" strokeWidth="3">
                      <path d="m4 10.5 4 4 8-9" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                  ) : (
                    position
                  )}
                </span>
                <span
                  className={cn(
                    "hidden text-sm font-bold sm:inline",
                    state === "current" ? "text-brand-strong" : "text-on-surface-2",
                  )}
                >
                  {step.label}
                  {state === "complete" && <span className="sr-only"> (concluída)</span>}
                  {state === "incomplete" && <span className="sr-only"> (pendente)</span>}
                </span>
              </span>
              {i < steps.length - 1 && (
                <span
                  aria-hidden="true"
                  className={cn("mx-3 h-0.5 min-w-4 flex-1", position < current ? "bg-brand" : "bg-border-1")}
                />
              )}
            </li>
          );
        })}
      </ol>
      {currentStep && (
        <p aria-hidden="true" className="mt-2 text-sm font-bold text-brand-strong sm:hidden">
          Etapa {current} de {steps.length} — {currentStep.label}
        </p>
      )}
    </nav>
  );
}
