"use client";

import { Logo } from "@/components/brand/logo";

import AppError from "./(app)/error";

/** Cobre erros fora das páginas (ex.: o layout da área logada não conseguiu carregar o usuário). */
export default function RootError(props: { error: Error & { digest?: string }; retry: () => void }) {
  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-8 bg-canvas px-4 py-10">
      <Logo size="lg" />
      <AppError {...props} />
    </main>
  );
}
