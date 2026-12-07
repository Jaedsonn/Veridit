import type { ComponentProps, ReactNode } from "react";

import { ArrowLeftIcon } from "./icons";
import { TextLink } from "./text-link";

/**
 * Cabeçalho de página (padrão Page Header do SLDS): link de retorno opcional, título (h1),
 * descrição, metadados e ações alinhadas à direita.
 */
export function PageHeader({
  title,
  description,
  meta,
  actions,
  back,
}: {
  title: ReactNode;
  description?: ReactNode;
  /** Linha de metadados abaixo do título (ex.: `Badge`, data). */
  meta?: ReactNode;
  actions?: ReactNode;
  back?: { href: ComponentProps<typeof TextLink>["href"]; label: string };
}) {
  return (
    <header className="flex flex-col gap-3">
      {back && back.href !== undefined && (
        <nav aria-label="Voltar">
          <TextLink href={back.href} className="inline-flex items-center gap-1.5 text-sm no-underline hover:underline">
            <ArrowLeftIcon className="size-4" />
            {back.label}
          </TextLink>
        </nav>
      )}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-1">
          <h1 className="text-page-title">{title}</h1>
          {description && <p className="text-on-surface-2">{description}</p>}
          {meta && <div className="flex flex-wrap items-center gap-2 pt-1">{meta}</div>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-3">{actions}</div>}
      </div>
    </header>
  );
}
