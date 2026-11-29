import type { TextareaHTMLAttributes } from "react";

import { cn } from "./cn";
import { fieldClasses } from "./input";

export type TextareaProps = TextareaHTMLAttributes<HTMLTextAreaElement> & {
  invalid?: boolean;
  /** Fonte monoespaçada e menor, para códigos (ex.: PIX copia e cola). */
  mono?: boolean;
};

/** `<textarea>` com o visual do `Input`, para o `FormField` ligar rótulo e erro. */
export function Textarea({ invalid, mono, className, ...rest }: TextareaProps) {
  return (
    <textarea
      aria-invalid={invalid || undefined}
      className={cn("block min-h-24 w-full px-3 py-2", mono ? "font-mono text-xs" : "text-base", fieldClasses(invalid), className)}
      {...rest}
    />
  );
}
