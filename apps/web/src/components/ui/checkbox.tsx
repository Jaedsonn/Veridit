import type { InputHTMLAttributes, ReactNode } from "react";

import { cn } from "./cn";

export type CheckboxProps = Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "children"> & {
  /** Texto ao lado da caixa; a área toda do rótulo é clicável (alvo >= 44px). */
  label: ReactNode;
  description?: ReactNode;
  invalid?: boolean;
};

/**
 * Caixa de seleção com rótulo próprio. Dentro do `FormField`, omita o `label` dele:
 * o `id`, o `invalid` e o `aria-describedby` chegam por `cloneElement`.
 */
export function Checkbox({ label, description, invalid, id, className, ...rest }: CheckboxProps) {
  return (
    <label htmlFor={id} className={cn("flex min-h-11 cursor-pointer items-start gap-3 py-2 text-sm", className)}>
      <input
        id={id}
        type="checkbox"
        aria-invalid={invalid || undefined}
        className={cn(
          "mt-0.5 size-5 shrink-0 cursor-pointer accent-brand",
          invalid && "outline outline-2 outline-error",
        )}
        {...rest}
      />
      <span className="flex flex-col">
        <span className="text-on-surface-1">{label}</span>
        {description && <span className="text-body-sm">{description}</span>}
      </span>
    </label>
  );
}
