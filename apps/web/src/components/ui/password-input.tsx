"use client";

import { useState } from "react";

import { cn } from "./cn";
import { fieldClasses, type InputProps } from "./input";

export function PasswordInput({ invalid, className, ...rest }: Omit<InputProps, "type">) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="relative">
      <input
        type={visible ? "text" : "password"}
        aria-invalid={invalid || undefined}
        className={cn("block min-h-11 w-full pr-20 pl-3 text-base", fieldClasses(invalid), className)}
        {...rest}
      />
      <button
        type="button"
        onClick={() => setVisible((v) => !v)}
        aria-pressed={visible}
        aria-controls={rest.id}
        className="absolute inset-y-1.5 right-1.5 rounded-1 px-3 text-sm font-bold text-brand hover:bg-brand-soft"
      >
        {visible ? "Ocultar" : "Mostrar"}
        <span className="sr-only"> senha</span>
      </button>
    </div>
  );
}
