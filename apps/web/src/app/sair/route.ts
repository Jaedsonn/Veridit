import { cookies } from "next/headers";
import { NextResponse, type NextRequest } from "next/server";

import { GATEWAY_TIMEOUT_MS, GATEWAY_URL } from "@/lib/config";
import { forwardedHeaders } from "@/lib/gateway";
import { ACCESS_COOKIE, REFRESH_COOKIE, refreshTokens } from "@/lib/tokens";

/**
 * Logout (#9) como Route Handler chamado por um <form method="post"> nativo.
 *
 * Por que não uma Server Action: o `redirect()` de uma action é uma navegação suave, e com
 * `cacheComponents` o Next guarda as últimas rotas num `<Activity>` escondido, com o estado
 * React de cada uma (`useActionState`, campos digitados, dados do perfil). Esse estado
 * sobrevivia ao logout e aparecia para a próxima conta na mesma aba. O 303 daqui é uma
 * navegação de documento: o navegador descarta a árvore React inteira.
 */
export async function POST(request: NextRequest) {
  // Server Actions já comparam Origin e Host; num Route Handler a checagem é nossa (CSRF).
  const origin = request.headers.get("origin");
  if (origin && new URL(origin).host !== request.headers.get("host")) {
    return new NextResponse(null, { status: 403 });
  }

  const store = await cookies();
  let access = store.get(ACCESS_COOKIE)?.value;
  let refresh = store.get(REFRESH_COOKIE)?.value;

  if (refresh) {
    const extra = await forwardedHeaders();
    // O gateway exige JWT em /api/auth/logout. Com o access vencido, renova antes e revoga
    // o token NOVO: revogar o antigo (já rotacionado) deixaria o sucessor vivo no banco.
    if (!access) {
      const tokens = await refreshTokens(GATEWAY_URL, refresh, extra);
      if (tokens) {
        access = tokens.access_token;
        refresh = tokens.refresh_token;
      }
    }
    if (access) {
      // Mesmo se o gateway falhar, os cookies são apagados: a pessoa sai de qualquer forma.
      await fetch(new URL("/api/auth/logout", GATEWAY_URL), {
        method: "POST",
        headers: {
          ...extra,
          Accept: "application/json",
          "Content-Type": "application/json",
          Authorization: `Bearer ${access}`,
        },
        body: JSON.stringify({ refresh_token: refresh }),
        signal: AbortSignal.timeout(GATEWAY_TIMEOUT_MS),
        cache: "no-store",
      }).catch(() => undefined);
    }
  }

  // 303: o navegador troca o POST por um GET em /entrar. Location relativo de propósito:
  // `request.url` traz o hostname em que o servidor escuta, não o Host que o navegador usou.
  const res = new NextResponse(null, { status: 303, headers: { Location: "/entrar" } });
  res.cookies.delete(ACCESS_COOKIE);
  res.cookies.delete(REFRESH_COOKIE);
  res.headers.set("Cache-Control", "no-store");
  return res;
}
