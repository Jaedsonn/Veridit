import type { HTMLAttributes } from "react";

import { cn } from "./cn";

export type BadgeVariant = "neutral" | "brand" | "success" | "warning" | "error";

const VARIANTS: Record<BadgeVariant, string> = {
  neutral: "border-border-1 bg-surface-container-3 text-on-surface-2",
  brand: "border-brand bg-brand text-on-brand",
  success: "border-success-border bg-success-soft text-success",
  warning: "border-warning-border bg-warning-soft text-warning",
  error: "border-error-border bg-error-soft text-error",
};

/** Rótulo curto de estado ("em breve", "mais escolhido", status do pedido). */
export function Badge({
  variant = "neutral",
  className,
  ...rest
}: HTMLAttributes<HTMLSpanElement> & { variant?: BadgeVariant }) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-bold whitespace-nowrap",
        VARIANTS[variant],
        className,
      )}
      {...rest}
    />
  );
}
