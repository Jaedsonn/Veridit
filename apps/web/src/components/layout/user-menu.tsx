import { getCurrentUser } from "@/lib/user";

function initials(name: string) {
  const parts = name.trim().split(/\s+/);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? (parts.at(-1)?.[0] ?? "") : "")).toUpperCase();
}

/** Nome do usuário + Sair. Lê a sessão, então fica atrás de Suspense no layout. */
export async function UserMenu({ logoutAction }: { logoutAction: () => Promise<void> }) {
  const user = await getCurrentUser();
  return (
    <div className="flex items-center gap-3 md:flex-col md:items-stretch">
      <div className="flex min-w-0 items-center gap-3">
        <span
          aria-hidden="true"
          className="flex size-10 shrink-0 items-center justify-center rounded-full bg-brand-strong text-sm font-extrabold text-on-brand"
        >
          {initials(user.name)}
        </span>
        <span className="hidden min-w-0 md:block">
          <span className="block truncate text-sm font-bold text-on-brand">{user.name}</span>
          <span className="block truncate text-xs text-on-brand-muted">{user.email}</span>
        </span>
        <span className="sr-only md:hidden">{user.name}</span>
      </div>
      {/* Form nativo (sem Server Action): o logout recarrega o documento e zera o estado React. */}
      <form method="post" action="/sair">
        <button
          type="submit"
          className="min-h-11 w-full rounded-2 px-4 text-sm font-bold text-on-brand ring-1 ring-on-brand-muted/50 hover:bg-brand-strong"
        >
          Sair
        </button>
      </form>
    </div>
  );
}
