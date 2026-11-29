import type { ReactNode } from "react";

import { cn } from "./cn";

export type AlertTone = "error" | "success" | "warning" | "info";

const TONES: Record<AlertTone, string> = {
  error: "border-error-border border-l-error bg-error-soft text-error",
  success: "border-success-border border-l-success bg-success-soft text-success",
  warning: "border-warning-border border-l-warning bg-warning-soft text-warning",
  info: "border-info-border border-l-info bg-info-soft text-info",
};

/** Erro usa `role="alert"` (anunciado na hora); os demais tons, `role="status"` (educado). */
export function Alert({ tone = "info", title, children }: { tone?: AlertTone; title?: string; children?: ReactNode }) {
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cn("rounded-2 border border-l-4 px-4 py-3 text-sm", TONES[tone])}
    >
      {title && <p className="font-bold">{title}</p>}
      {children && <div className={title ? "mt-1" : undefined}>{children}</div>}
    </div>
  );
}
