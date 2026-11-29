import type { ReactNode } from "react";

import { cn } from "./cn";

export type RadioOption = { value: string; label: ReactNode; description?: ReactNode; disabled?: boolean };

/**
 * Grupo de opções em cartões (radio nativo). Use dentro de `<FormField group label="...">`:
 * a legenda do fieldset nomeia o grupo e o erro chega por `invalid`.
 * Controlado (`value` + `onValueChange`) ou não controlado (`defaultValue`).
 */
export function RadioGroup({
  name,
  options,
  value,
  defaultValue,
  onValueChange,
  invalid,
  disabled,
  columns = 1,
}: {
  name: string;
  options: RadioOption[];
  value?: string;
  defaultValue?: string;
  onValueChange?: (value: string) => void;
  invalid?: boolean;
  disabled?: boolean;
  columns?: 1 | 2;
}) {
  return (
    <div className={cn("grid gap-2", columns === 2 && "sm:grid-cols-2")}>
      {options.map((option) => (
        <label
          key={option.value}
          className={cn(
            "flex min-h-11 cursor-pointer items-start gap-3 rounded-2 border-2 bg-surface-container-1 p-3",
            "has-[:checked]:border-brand has-[:checked]:bg-brand-soft has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-focus",
            "has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-60",
            invalid ? "border-error" : "border-border-1 hover:border-border-2",
          )}
        >
          <input
            type="radio"
            name={name}
            value={option.value}
            checked={value === undefined ? undefined : value === option.value}
            defaultChecked={value === undefined ? defaultValue === option.value : undefined}
            onChange={() => onValueChange?.(option.value)}
            disabled={disabled || option.disabled}
            className="mt-1 size-4 shrink-0 cursor-pointer accent-brand"
          />
          <span className="flex flex-col">
            <span className="font-bold text-on-surface-1">{option.label}</span>
            {option.description && <span className="text-body-sm">{option.description}</span>}
          </span>
        </label>
      ))}
    </div>
  );
}
