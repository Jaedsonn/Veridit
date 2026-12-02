import { cn } from "@/components/ui/cn";

type Tone = "dark" | "light";

/**
 * Selo do Veriditi: escudo com marca de verificação, o símbolo da prova autenticada.
 * `dark` = selo azul-marinho para fundos claros; `light` = selo branco para fundos da marca.
 */
export function LogoMark({ tone = "dark", className }: { tone?: Tone; className?: string }) {
  const shield = tone === "light" ? "var(--color-on-brand)" : "var(--color-brand)";
  const check = tone === "light" ? "var(--color-brand)" : "var(--color-on-brand)";
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" focusable="false" className={cn("size-8 shrink-0", className)}>
      <path d="M16 2.5 5 6.8v8c0 6.6 4.6 12.2 11 14.7 6.4-2.5 11-8.1 11-14.7v-8L16 2.5Z" fill={shield} />
      <path
        d="M16 6.4 8.6 9.3v5.5c0 4.6 3 8.5 7.4 10.3"
        fill="none"
        stroke={check}
        strokeOpacity="0.35"
        strokeWidth="1.2"
        strokeLinecap="round"
      />
      <path
        d="m11.2 16.2 3.4 3.4 6.4-7"
        fill="none"
        stroke={check}
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

/** Selo + wordmark. O nome é texto real (lido pelos leitores de tela); o selo é decorativo. */
export function Logo({
  className,
  tone = "dark",
  size = "md",
}: {
  className?: string;
  tone?: Tone;
  size?: "sm" | "md" | "lg";
}) {
  return (
    <span className={cn("inline-flex items-center gap-2", className)}>
      <LogoMark
        tone={tone}
        className={size === "sm" ? "size-7" : size === "lg" ? "size-10" : "size-8"}
      />
      <span
        className={cn(
          "font-extrabold tracking-tight",
          size === "sm" ? "text-lg" : size === "lg" ? "text-3xl" : "text-xl",
          tone === "light" ? "text-on-brand" : "text-brand-strong",
        )}
      >
        Veriditi
      </span>
    </span>
  );
}
