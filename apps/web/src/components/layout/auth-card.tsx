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
