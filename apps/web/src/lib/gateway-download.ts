import "server-only";

import { cookies } from "next/headers";

import { GATEWAY_URL } from "./config";
import { forwardedHeaders } from "./gateway";
import { ACCESS_COOKIE } from "./tokens";

const PASS_HEADERS = ["content-type", "content-disposition", "content-length", "x-content-sha256"];

/**
 * Entrega um arquivo do gateway ao navegador em stream (#32): o cookie vira Bearer aqui e a URL
 * interna do storage nunca chega ao cliente. O gateway renova a sessão no `proxy.ts` antes.
 */
export async function streamFromGateway(path: string): Promise<Response> {
  const token = (await cookies()).get(ACCESS_COOKIE)?.value;
  if (!token) return new Response("Sua sessão expirou. Entre novamente.", { status: 401 });

  let res: Response;
  try {
    res = await fetch(new URL(path, GATEWAY_URL), {
      headers: { Authorization: `Bearer ${token}`, ...(await forwardedHeaders()) },
      cache: "no-store",
    });
  } catch {
    return new Response("Não foi possível baixar o arquivo agora. Tente novamente.", { status: 503 });
  }

  if (!res.ok) {
    let message = "Não foi possível baixar o arquivo.";
    try {
      const body = (await res.json()) as { detail?: { message?: string } | string; message?: string };
      const detail = typeof body.detail === "object" ? body.detail?.message : undefined;
      message = detail ?? body.message ?? message;
    } catch {
      /* corpo sem JSON: fica a mensagem genérica */
    }
    return new Response(message, { status: res.status, headers: { "Content-Type": "text/plain; charset=utf-8" } });
  }

  const headers = new Headers({ "Cache-Control": "private, no-store" });
  for (const name of PASS_HEADERS) {
    const value = res.headers.get(name);
    if (value) headers.set(name, value);
  }
  return new Response(res.body, { status: 200, headers });
}
