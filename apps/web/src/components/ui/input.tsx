import type { InputHTMLAttributes } from "react";

import { cn } from "./cn";

export type InputProps = InputHTMLAttributes<HTMLInputElement> & { invalid?: boolean };

/**
 * Base visual de todo campo de texto (Input, Select, Textarea, PasswordInput, OtpInput):
 * fundo, borda, hover, foco e erro. Não define padding nem tamanho, para cada
 * componente compor o seu sem classes conflitantes.
 */
export function fieldClasses(invalid?: boolean) {
  return cn(
    "rounded-2 border-2 bg-surface-container-1 text-on-surface-1",
    "placeholder:text-on-surface-3 focus:outline-none focus:ring-2",
    "disabled:cursor-not-allowed disabled:bg-surface-container-3 disabled:text-on-surface-3 disabled:hover:border-border-1",
    invalid
      ? "border-error focus:border-error focus:ring-error/30"
      : "border-border-1 hover:border-border-2 focus:border-focus focus:ring-focus/30",
  );
}

export function inputClasses(invalid?: boolean, className?: string) {
  return cn("block min-h-11 w-full px-3 text-base", fieldClasses(invalid), className);
}

export function Input({ invalid, className, ...rest }: InputProps) {
  return <input aria-invalid={invalid || undefined} className={inputClasses(invalid, className)} {...rest} />;
}
