import type { ButtonHTMLAttributes } from "react";

import { cn } from "./cn";
import { Spinner } from "./spinner";

type Variant = "primary" | "secondary" | "ghost";

const VARIANTS: Record<Variant, string> = {
  primary: "bg-brand text-on-brand hover:bg-brand-strong",
  secondary: "bg-surface-container-1 text-brand-strong ring-1 ring-brand/30 hover:bg-canvas",
  ghost: "text-brand hover:bg-brand-soft",
};

export type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: Variant;
  /** Mostra spinner e desabilita (evita envio duplo). */
  pending?: boolean;
  /** Texto lido pelos leitores de tela enquanto `pending` (padrão: "Enviando"). */
  pendingLabel?: string;
  fullWidth?: boolean;
};

export function buttonClasses(variant: Variant = "primary", fullWidth = false, className?: string) {
  return cn(
    "inline-flex min-h-11 items-center justify-center gap-2 rounded-2 px-5 text-sm font-bold transition-colors",
    "disabled:cursor-not-allowed disabled:opacity-60",
    VARIANTS[variant],
    fullWidth && "w-full",
    className,
  );
}

export function Button({
  variant = "primary",
  pending = false,
  pendingLabel = "Enviando",
  fullWidth = false,
  className,
  disabled,
  children,
  type = "button",
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      className={buttonClasses(variant, fullWidth, className)}
      disabled={disabled || pending}
      aria-busy={pending || undefined}
      {...rest}
    >
      {pending && <Spinner label={pendingLabel} />}
      {children}
    </button>
  );
}
