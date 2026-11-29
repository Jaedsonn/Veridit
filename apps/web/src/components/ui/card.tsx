import type { HTMLAttributes, ReactNode } from "react";

import { cn } from "./cn";

export function Card({ className, ...rest }: HTMLAttributes<HTMLElement>) {
  return (
    <section
      className={cn("rounded-4 border border-border-1 bg-surface-container-1 p-6 shadow-1 sm:p-8", className)}
      {...rest}
    />
  );
}

export function CardTitle({
  children,
  as: Tag = "h2",
  id,
}: {
  children: ReactNode;
  as?: "h1" | "h2" | "h3";
  /** Para o `aria-labelledby` do `Card`. */
  id?: string;
}) {
  return (
    <Tag id={id} className="text-section-title">
      {children}
    </Tag>
  );
}
