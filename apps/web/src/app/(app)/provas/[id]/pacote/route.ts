import { isUuid } from "@/lib/evidences";
import { streamFromGateway } from "@/lib/gateway-download";

/** Baixa o pacote .zip (arquivos conferidos, manifest, README e linha do tempo). */
export async function GET(_request: Request, ctx: RouteContext<"/provas/[id]/pacote">) {
  const { id } = await ctx.params;
  if (!isUuid(id)) return new Response("Pedido inválido.", { status: 400 });
  return streamFromGateway(`/api/evidences/${id}/package`);
}
