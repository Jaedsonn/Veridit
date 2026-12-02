import type { ReactNode } from "react";

import { Card, CardFooter } from "@/components/ui/card";
import { cn } from "@/components/ui/cn";

/**
 * Card das telas de entrada. `md` (448px) para login, verificação e recuperação; `lg`
 * (576px) para o cadastro, que tem campos lado a lado. `footer` vira a faixa inferior.
 */
export function AuthCard({
  size = "md",
  footer,
  children,
}: {
  size?: "md" | "lg";
  footer?: ReactNode;
  children: ReactNode;
}) {
  return (
    <Card className={cn("w-full shadow-2", size === "lg" ? "max-w-xl" : "max-w-md")}>
      {children}
      {footer && <CardFooter className="mt-6 text-center">{footer}</CardFooter>}
    </Card>
  );
}

/**
 * Cabeçalho centralizado das telas de entrada: ícone opcional num selo suave, título (h1)
 * e descrição.
 */
export function AuthHeader({
  icon,
  title,
  description,
}: {
  icon?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-col items-center gap-3 text-center">
      {icon && (
        <span
          aria-hidden="true"
          className="flex size-12 items-center justify-center rounded-full bg-brand-soft text-brand [&_svg]:size-6"
        >
          {icon}
        </span>
      )}
      <div className="flex flex-col gap-1.5">
        <h1 className="text-section-title sm:text-scale-6">{title}</h1>
        {description && <p className="text-body-sm">{description}</p>}
      </div>
    </div>
  );
}
