import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "./cn";

export function Card({ className, ...rest }: HTMLAttributes<HTMLElement>) {
  return (
    <section
      className={cn("rounded-4 border border-border-1 bg-surface-container-1 p-6 shadow-1 sm:p-8", className)}
      {...rest}
    />
  );
}

export function CardTitle({
  children,
  as: Tag = "h2",
  id,
  className,
}: {
  children: ReactNode;
  as?: "h1" | "h2" | "h3";
  /** Para o `aria-labelledby` do `Card`. */
  id?: string;
  className?: string;
}) {
  return (
    <Tag id={id} className={cn("text-section-title", className)}>
      {children}
    </Tag>
  );
}

/**
 * Cabeçalho de card: ícone opcional, título, descrição e ação à direita, separado do corpo
 * por um divisor. Use dentro de um `Card` com `p-0` ou deixe o padding do card agir.
 */
export function CardHeader({
  title,
  titleAs,
  titleId,
  description,
  icon,
  action,
  divider = false,
}: {
  title: ReactNode;
  titleAs?: "h1" | "h2" | "h3";
  titleId?: string;
  description?: ReactNode;
  icon?: ReactNode;
  action?: ReactNode;
  /** Linha abaixo do cabeçalho, para cards com corpo longo (formulários). */
  divider?: boolean;
}) {
  return (
    <div
      className={cn(
        "flex flex-wrap items-start justify-between gap-3",
        divider && "-mx-6 border-b border-border-1 px-6 pb-5 sm:-mx-8 sm:px-8",
      )}
    >
      <div className="flex min-w-0 flex-1 basis-56 items-start gap-3">
        {icon && (
          <span
            aria-hidden="true"
            className="flex size-10 shrink-0 items-center justify-center rounded-3 bg-brand-soft text-brand"
          >
            {icon}
          </span>
        )}
        <div className="flex min-w-0 flex-col gap-1">
          <CardTitle as={titleAs} id={titleId}>
            {title}
          </CardTitle>
          {description && <p className="text-body-sm">{description}</p>}
        </div>
      </div>
      {action && <div className="flex shrink-0 flex-wrap items-center gap-2">{action}</div>}
    </div>
  );
}

/** Faixa inferior do card, em superfície interna (links secundários, avisos). */
export function CardFooter({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "-mx-6 -mb-6 rounded-b-4 border-t border-border-1 bg-surface-container-2 px-6 py-4 text-body-sm sm:-mx-8 sm:-mb-8 sm:px-8",
        className,
      )}
      {...rest}
    />
  );
}
