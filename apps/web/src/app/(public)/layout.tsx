import { AuthShell } from "@/components/layout/auth-shell";

/** Telas de entrada: tela dividida com a coluna da marca à esquerda. */
export default function PublicLayout({ children }: LayoutProps<"/">) {
  return <AuthShell>{children}</AuthShell>;
}
