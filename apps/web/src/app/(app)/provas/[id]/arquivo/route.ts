import type { NextRequest } from "next/server";

import { isEvidenceKind, isUuid } from "@/lib/evidences";
import { streamFromGateway } from "@/lib/gateway-download";

/** Baixa um arquivo da prova (`?tipo=screenshot|video|html`); o storage confere o hash antes. */
export async function GET(request: NextRequest, ctx: RouteContext<"/provas/[id]/arquivo">) {
  const { id } = await ctx.params;
  const tipo = request.nextUrl.searchParams.get("tipo") ?? undefined;
  if (!isUuid(id) || !isEvidenceKind(tipo)) return new Response("Pedido inválido.", { status: 400 });
  return streamFromGateway(`/api/evidences/${id}/download?file=${tipo}`);
}
