import Link from "next/link";
import type { ButtonHTMLAttributes, ComponentProps } from "react";

import { cn } from "./cn";

type Tone = "brand" | "on-brand";

const TONES: Record<Tone, string> = {
  brand: "text-brand hover:text-brand-strong",
  "on-brand": "text-on-brand hover:text-on-brand-muted",
};

export function textLinkClasses(tone: Tone = "brand", className?: string) {
  return cn("rounded-1 font-bold underline underline-offset-2", TONES[tone], className);
}

type AsLink = Omit<ComponentProps<typeof Link>, "className"> & { href: ComponentProps<typeof Link>["href"] };
type AsButton = Omit<ButtonHTMLAttributes<HTMLButtonElement>, "className"> & { href?: undefined };

/**
 * Link de texto. Com `href` renderiza um `<Link>` do Next; sem `href`, um `<button>` com
 * o mesmo visual (ação que não navega). Em linha de texto o alvo de toque é o da própria linha.
 */
export function TextLink({ tone = "brand", className, ...props }: (AsLink | AsButton) & { tone?: Tone; className?: string }) {
  const classes = textLinkClasses(tone, className);
  if (props.href !== undefined) return <Link className={classes} {...(props as AsLink)} />;
  const { type = "button", ...rest } = props as AsButton;
  return <button type={type} className={classes} {...rest} />;
}
