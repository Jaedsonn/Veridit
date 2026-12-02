"use client";

import Link from "next/link";
import { Suspense, useId, useRef, useState, type MouseEvent, type ReactNode } from "react";

import { Logo } from "@/components/brand/logo";
import { CloseIcon, MenuIcon } from "@/components/ui/icons";

import { NavLinks, NavList, type NavGroup } from "./app-nav";

/**
 * Menu gaveta do celular (< md). Usa `<dialog>` modal: o navegador prende o foco dentro
 * da gaveta, deixa o resto da página inerte, fecha com `Esc` e devolve o foco ao botão
 * que abriu. Clicar no overlay ou em qualquer link também fecha.
 */
export function MobileNav({ groups, userMenu }: { groups: readonly NavGroup[]; userMenu: ReactNode }) {
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const dialogId = useId();

  function show() {
    dialogRef.current?.showModal();
    setOpen(true);
  }

  // O estado acompanha cada caminho de fechamento: o evento `close` do <dialog> é assíncrono
  // e não chega de forma confiável em todos os navegadores.
  function hide() {
    dialogRef.current?.close();
    setOpen(false);
  }

  function onDialogClick(e: MouseEvent<HTMLDialogElement>) {
    // O ::backdrop pertence ao próprio <dialog>: o clique fora do painel chega com target === dialog
    if (e.target === e.currentTarget) return hide();
    if ((e.target as HTMLElement).closest("a")) hide();
  }

  return (
    <>
      <button
        type="button"
        onClick={show}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={dialogId}
        className="-ml-2 inline-flex size-11 items-center justify-center rounded-2 text-on-surface-1 hover:bg-surface-container-2"
      >
        <MenuIcon />
        <span className="sr-only">Abrir menu</span>
      </button>

      <dialog
        ref={dialogRef}
        id={dialogId}
        aria-label="Menu principal"
        onCancel={() => setOpen(false)}
        onClose={() => setOpen(false)}
        onClick={onDialogClick}
        className="m-0 h-dvh max-h-none w-80 max-w-[85vw] bg-surface-container-1 p-0 text-on-surface-1 shadow-3 backdrop:bg-on-surface-1/40 open:flex"
      >
        <div className="flex w-full flex-col">
          <div className="flex h-16 shrink-0 items-center justify-between border-b border-border-1 px-4">
            <Link href="/painel" className="rounded-2">
              <Logo size="sm" />
            </Link>
            <button
              type="button"
              onClick={hide}
              className="inline-flex size-11 items-center justify-center rounded-2 text-on-surface-2 hover:bg-surface-container-2 hover:text-on-surface-1"
            >
              <CloseIcon />
              <span className="sr-only">Fechar menu</span>
            </button>
          </div>
          <nav aria-label="Navegação principal" className="flex-1 overflow-y-auto px-3 py-5">
            <Suspense fallback={<NavList groups={groups} />}>
              <NavLinks groups={groups} />
            </Suspense>
          </nav>
          <div className="shrink-0 border-t border-border-1 p-3">{userMenu}</div>
        </div>
      </dialog>
    </>
  );
}
