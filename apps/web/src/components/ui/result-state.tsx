import type { ReactNode } from "react";

import { cn } from "./cn";
import { AlertTriangleIcon, CheckCircleIcon, InfoIcon, XCircleIcon } from "./icons";

export type ResultTone = "success" | "error" | "warning" | "info";

const TONES: Record<ResultTone, { ring: string; Icon: typeof InfoIcon }> = {
  success: { ring: "bg-success-soft text-success ring-success-soft/60", Icon: CheckCircleIcon },
  error: { ring: "bg-error-soft text-error ring-error-soft/60", Icon: XCircleIcon },
  warning: { ring: "bg-warning-soft text-warning ring-warning-soft/60", Icon: AlertTriangleIcon },
  info: { ring: "bg-info-soft text-info ring-info-soft/60", Icon: InfoIcon },
};

/**
 * Desfecho de um fluxo (e-mail confirmado, senha redefinida, PIX pago, link expirado):
 * ícone grande no tom, título, explicação e ações. O título é o foco da tela, então o
 * nível do heading é configurável (`h1` nas telas de autenticação).
 */
export function ResultState({
  tone,
  title,
  titleAs: Title = "h2",
  children,
  actions,
  icon,
  align = "center",
}: {
  tone: ResultTone;
  title: ReactNode;
  titleAs?: "h1" | "h2" | "h3";
  children?: ReactNode;
  actions?: ReactNode;
  /** Substitui o ícone padrão do tom. */
  icon?: ReactNode;
  align?: "center" | "start";
}) {
  const { ring, Icon } = TONES[tone];
  return (
    <div className={cn("flex flex-col gap-4", align === "center" ? "items-center text-center" : "items-start")}>
      <span
        aria-hidden="true"
        className={cn("flex size-14 items-center justify-center rounded-full ring-8 [&_svg]:size-7", ring)}
      >
        {icon ?? <Icon />}
      </span>
      <div className="flex flex-col gap-2">
        <Title className="text-section-title">{title}</Title>
        {children && <div className="text-body-sm">{children}</div>}
      </div>
      {actions && (
        <div className={cn("flex w-full flex-col gap-3 pt-1 sm:flex-row", align === "center" && "sm:justify-center")}>
          {actions}
        </div>
      )}
    </div>
  );
}
