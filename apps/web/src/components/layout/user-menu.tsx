import { LogOutIcon } from "@/components/ui/icons";
import { getCurrentUser } from "@/lib/user";

import { TenantSwitcher } from "./tenant-switcher";

function initials(name: string) {
  const parts = name.trim().split(/\s+/);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? (parts.at(-1)?.[0] ?? "") : "")).toUpperCase();
}

/** Cartão do usuário no rodapé da sidebar e do menu gaveta. Lê a sessão: fica atrás de Suspense. */
export async function UserMenu() {
  const user = await getCurrentUser();
  return (
    <div className="flex flex-col gap-2 rounded-3 border border-border-1 bg-surface-container-2 p-3">
      <div className="flex min-w-0 items-center gap-3">
        <span
          aria-hidden="true"
          className="flex size-10 shrink-0 items-center justify-center rounded-full bg-brand text-sm font-extrabold text-on-brand"
        >
          {initials(user.name)}
        </span>
        <span className="min-w-0">
          <span className="block truncate text-sm font-bold text-on-surface-1">{user.name}</span>
          <span className="block truncate text-xs text-on-surface-2">{user.email}</span>
        </span>
      </div>
      <TenantSwitcher
        userId={user.id}
        userName={user.name}
        activeTenant={user.active_tenant}
        organizations={user.organizations}
      />
      {/* Form nativo (sem Server Action): o logout recarrega o documento e zera o estado React. */}
      <form method="post" action="/sair">
        <button
          type="submit"
          className="flex min-h-11 w-full items-center justify-center gap-2 rounded-2 px-3 text-sm font-bold text-on-surface-2 transition-colors hover:bg-surface-container-3 hover:text-on-surface-1"
        >
          <LogOutIcon className="size-4" />
          Sair
        </button>
      </form>
    </div>
  );
}

/** Placeholder do cartão enquanto a sessão carrega. */
export function UserMenuFallback() {
  return <div aria-hidden="true" className="h-31 rounded-3 border border-border-1 bg-surface-container-2" />;
}
