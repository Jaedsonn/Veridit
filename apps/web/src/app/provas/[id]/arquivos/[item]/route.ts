import type { NextRequest } from "next/server";

import { UUID } from "@/lib/evidence";
import { gatewayResponse } from "@/lib/gateway";

const files = new Set(["screenshot", "video", "html", "manifest"]);
const copiedHeaders = ["content-type", "content-disposition", "x-content-sha256", "retry-after"];

export async function GET(request: NextRequest, context: RouteContext<"/provas/[id]/arquivos/[item]">) {
  const { id, item } = await context.params;
  if (!UUID.test(id) || (!files.has(item) && item !== "package" && item !== "report")) {
    return new Response("Arquivo não encontrado.", { status: 404 });
  }

  const segment = files.has(item) ? `download?file=${item}` : item;
  try {
    const result = await gatewayResponse(`/api/evidences/${id}/${segment}`, { signal: request.signal });
    const headers = new Headers({ "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff" });
    for (const name of copiedHeaders) {
      const value = result.headers.get(name);
      if (value) headers.set(name, value);
    }

    const type = result.headers.get("content-type");
    const media = (
      (item === "screenshot" && ["image/png", "image/jpeg", "image/webp"].includes(type ?? "")) ||
      (item === "video" && ["video/webm", "video/mp4"].includes(type ?? ""))
    );
    if (result.ok && media && request.nextUrl.searchParams.get("visualizar") === "1") {
      headers.set("Content-Disposition", "inline");
    }
    return new Response(result.body, { status: result.status, headers });
  } catch {
    return new Response("O arquivo está indisponível. Tente novamente.", { status: 503 });
  }
}
