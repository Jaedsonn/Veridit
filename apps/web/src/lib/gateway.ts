import "server-only";

import { cookies, headers } from "next/headers";

import { GATEWAY_TIMEOUT_MS, GATEWAY_URL } from "./config";
import { parseApiError, unavailableError, type ApiError } from "./errors";
import { ACCESS_COOKIE, REFRESH_COOKIE, refreshTokens, sessionCookies } from "./tokens";

export type ApiResult<T> = { ok: true; status: number; data: T } | { ok: false; error: ApiError };

type GatewayInit = {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  upload?: Blob;
  timeoutMs?: number;
  /** Envia `Authorization: Bearer` a partir do cookie (padrão: true). */
  auth?: boolean;
  signal?: AbortSignal;
  /** Headers extras que o gateway repassa (ex.: `Idempotency-Key` dos pedidos, #22). */
  headers?: Record<string, string>;
};

/** Repassa o IP real do usuário: a auditoria precisa dele (ADR-001 / #11). */
export async function forwardedHeaders(): Promise<Record<string, string>> {
  const h = await headers();
  const out: Record<string, string> = {};
  const xff = h.get("x-forwarded-for");
  const realIp = h.get("x-real-ip");
  if (xff) out["X-Forwarded-For"] = xff;
  else if (realIp) out["X-Forwarded-For"] = realIp;
  const ua = h.get("user-agent");
  if (ua) out["User-Agent"] = ua;
  return out;
}

async function send(path: string, init: GatewayInit, token: string | undefined, extra: Record<string, string>) {
  const reqHeaders: Record<string, string> = { Accept: "application/json", ...extra, ...init.headers };
  if (init.body !== undefined) reqHeaders["Content-Type"] = "application/json";
  if (token) reqHeaders.Authorization = `Bearer ${token}`;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), init.timeoutMs ?? GATEWAY_TIMEOUT_MS);
  try {
    return await fetch(new URL(path, GATEWAY_URL), {
      method: init.method ?? "GET",
      headers: reqHeaders,
      body: init.upload ?? (init.body === undefined ? undefined : JSON.stringify(init.body)),
      signal: init.signal ? AbortSignal.any([init.signal, controller.signal]) : controller.signal,
      cache: "no-store",
      redirect: "manual",
    });
  } finally {
    clearTimeout(timer);
  }
}

/** Reutilizado nas rotas de arquivo para manter o corpo em streaming. */
export async function gatewayResponse(path: string, init: GatewayInit = {}): Promise<Response> {
  const useAuth = init.auth ?? true;
  const store = await cookies();
  const extra = await forwardedHeaders();
  const token = useAuth ? store.get(ACCESS_COOKIE)?.value : undefined;
  const refresh = useAuth ? store.get(REFRESH_COOKIE)?.value : undefined;

  let res: Response | undefined;
  if (!useAuth || token) res = await send(path, init, token, extra);

  if (useAuth && (!res || res.status === 401) && refresh) {
    const tokens = await refreshTokens(GATEWAY_URL, refresh, extra);
    if (tokens) {
      try {
        for (const c of sessionCookies(tokens)) store.set(c.name, c.value, c.options);
      } catch {
        // O proxy renova antes do render de um Server Component, que não pode escrever cookies.
      }
      await res?.body?.cancel();
      return send(path, init, tokens.access_token, extra);
    }
  }
  return res ?? new Response(null, { status: 401 });
}

export async function gatewayFetch<T = unknown>(path: string, init: GatewayInit = {}): Promise<ApiResult<T>> {
  try {
    const res = await gatewayResponse(path, {
      ...init,
      signal: init.signal ?? AbortSignal.timeout(GATEWAY_TIMEOUT_MS),
    });
    const text = await res.text();
    const body: unknown = text ? safeJson(text) : null;
    if (!res.ok) {
      return { ok: false, error: parseApiError(res.status, body, res.headers.get("retry-after")) };
    }
    return { ok: true, status: res.status, data: body as T };
  } catch {
    return { ok: false, error: unavailableError() };
  }
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}
