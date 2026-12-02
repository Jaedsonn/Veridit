import type { ReactNode } from "react";

import { cn } from "./cn";
import { AlertTriangleIcon, CheckCircleIcon, InfoIcon, XCircleIcon } from "./icons";

export type AlertTone = "error" | "success" | "warning" | "info";

const TONES: Record<AlertTone, string> = {
  error: "border-error-border bg-error-soft text-error",
  success: "border-success-border bg-success-soft text-success",
  warning: "border-warning-border bg-warning-soft text-warning",
  info: "border-info-border bg-info-soft text-info",
};

const ICONS: Record<AlertTone, typeof InfoIcon> = {
  error: XCircleIcon,
  success: CheckCircleIcon,
  warning: AlertTriangleIcon,
  info: InfoIcon,
};

/** Erro usa `role="alert"` (anunciado na hora); os demais tons, `role="status"` (educado). */
export function Alert({ tone = "info", title, children }: { tone?: AlertTone; title?: string; children?: ReactNode }) {
  const Icon = ICONS[tone];
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cn("flex gap-3 rounded-3 border px-4 py-3 text-sm", TONES[tone])}
    >
      <Icon className="mt-px" />
      <div className="min-w-0 flex-1">
        {title && <p className="font-bold">{title}</p>}
        {children && <div className={cn(title && "mt-1", "text-on-surface-1")}>{children}</div>}
      </div>
    </div>
  );
}
