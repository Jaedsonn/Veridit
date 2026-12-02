import { AuthShell } from "@/components/layout/auth-shell";

/** Telas de entrada: composição centralizada, com a largura do card definida por página. */
export default function PublicLayout({ children }: LayoutProps<"/">) {
  return <AuthShell>{children}</AuthShell>;
}
