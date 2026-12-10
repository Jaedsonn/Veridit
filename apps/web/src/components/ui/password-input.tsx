"use client";

import { useState } from "react";

import { cn } from "./cn";
import { fieldClasses, type InputProps } from "./input";
import { EyeIcon, EyeOffIcon } from "./icons";

export function PasswordInput({ invalid, className, ...rest }: Omit<InputProps, "type">) {
  const [visible, setVisible] = useState(false);
  return (
    <div className="relative">
      <input
        type={visible ? "text" : "password"}
        aria-invalid={invalid || undefined}
        className={cn("block min-h-11 w-full pr-12 pl-3 text-base", fieldClasses(invalid), className)}
        {...rest}
      />
      <button
        type="button"
        onClick={() => setVisible((v) => !v)}
        aria-pressed={visible}
        aria-controls={rest.id}
        className="absolute inset-y-1.5 right-1.5 flex items-center gap-1 rounded-1 px-2.5 text-sm font-bold text-brand hover:bg-brand-soft"
      >
        {visible ? <EyeOffIcon className="size-4.5" /> : <EyeIcon className="size-4.5" />}
        <span className="sr-only">{visible ? "Ocultar" : "Mostrar"} senha</span>
      </button>
    </div>
  );
}
