import { type NextRequest } from "next/server";

import { UUID } from "@/lib/evidence";
import { gatewayResponse } from "@/lib/gateway";
import { MAX_INTERACTIVE_MEDIA_BYTES } from "@/lib/interactive-capture";
import { ACCESS_COOKIE, REFRESH_COOKIE } from "@/lib/tokens";

const MAX_BODY_BYTES = MAX_INTERACTIVE_MEDIA_BYTES + 32 * 1024;
const UPLOAD_TIMEOUT_MS = 160_000;

function failure(status: number, code: string, message: string) {
  return Response.json({ detail: { code, message } }, { status });
}

export async function POST(request: NextRequest) {
  const origin = request.headers.get("origin");
  if (!origin || URL.parse(origin)?.host !== request.headers.get("host")) {
    return failure(403, "forbidden", "Requisição de origem inválida.");
  }
  if (!request.cookies.has(ACCESS_COOKIE) && !request.cookies.has(REFRESH_COOKIE)) {
    return failure(401, "unauthorized", "Sua sessão expirou.");
  }
  const key = request.headers.get("idempotency-key");
  const contentType = request.headers.get("content-type");
  if (!key || !UUID.test(key) || !contentType?.toLowerCase().startsWith("multipart/form-data;") || !request.body) {
    return failure(422, "invalid_interactive_capture", "Envie os dados e o arquivo da captura.");
  }
  const tooLarge = () => failure(413, "body_too_large", "O arquivo ultrapassa o limite de 16 MiB.");
  if (Number(request.headers.get("content-length")) > MAX_BODY_BYTES) return tooLarge();

  // Corpo limitado e reutilizável quando o gateway pedir para renovar a sessão.
  const reader = request.body.getReader();
  const parts: Uint8Array<ArrayBuffer>[] = [];
  let size = 0;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > MAX_BODY_BYTES) {
        await reader.cancel();
        return tooLarge();
      }
      parts.push(Uint8Array.from(value));
    }
    return await gatewayResponse("/api/captures/interactive", {
      method: "POST",
      upload: new Blob(parts),
      timeoutMs: UPLOAD_TIMEOUT_MS,
      signal: request.signal,
      headers: { "Content-Type": contentType, "Idempotency-Key": key },
    });
  } catch {
    return failure(503, "capture_unavailable", "Não foi possível confirmar o envio. Tente salvar novamente.");
  } finally {
    reader.releaseLock();
  }
}
