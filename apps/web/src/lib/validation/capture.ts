import { z } from "zod";

import { CAPTURE_TYPES } from "@/lib/evidence";

const duration = z.coerce.number().int().min(10).max(60);

export const captureSchema = z.object({
  title: z.string().trim().min(1, "Informe o título do registro.").max(120, "Use até 120 caracteres."),
  url: z.string().trim().max(2048).pipe(
    z.url({ protocol: /^https?$/, error: "Informe um endereço HTTP ou HTTPS válido." }),
  ),
  type: z.enum(CAPTURE_TYPES, "Escolha o tipo de registro."),
  device: z.enum(["desktop", "mobile"], "Escolha o tipo de tela."),
  notes: z.string().trim().max(500, "Use até 500 caracteres.").optional(),
  duration: z.string().optional(),
}).superRefine((value, context) => {
  if (value.type === "video" && !duration.safeParse(value.duration).success) {
    context.addIssue({ code: "custom", path: ["duration"], message: "Use uma duração entre 10 e 60 segundos." });
  }
});
