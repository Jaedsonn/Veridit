import { NextResponse } from "next/server";

import { ACCESS_COOKIE, REFRESH_COOKIE } from "@/lib/tokens";

/**
 * Sessão inválida detectada durante o render (Server Components não podem
 * apagar cookies). Limpa os cookies e volta para /entrar com o aviso (#14).
 *
 * Location relativo: `request.url` num Route Handler traz o hostname em que o servidor
 * escuta (`0.0.0.0` no Docker), não o Host que o navegador usou.
 */
export function GET() {
  const res = new NextResponse(null, { status: 307, headers: { Location: "/entrar?expirado=1" } });
  res.cookies.delete(ACCESS_COOKIE);
  res.cookies.delete(REFRESH_COOKIE);
  return res;
}
