import type { TextareaHTMLAttributes } from "react";

import { cn } from "./cn";
import { fieldClasses } from "./input";

export type TextareaProps = TextareaHTMLAttributes<HTMLTextAreaElement> & { invalid?: boolean };

/** `<textarea>` com o visual do `Input`, para o `FormField` ligar rótulo e erro. */
export function Textarea({ invalid, className, ...rest }: TextareaProps) {
  return (
    <textarea
      aria-invalid={invalid || undefined}
      className={cn("block min-h-24 w-full px-3 py-2 text-base", fieldClasses(invalid), className)}
      {...rest}
    />
  );
}
