import { z } from "zod";

/** Mesmas regras de `services/capture/src/capture_service/schemas.py` (REQ08, Apêndice A). */
export const CAPTURE_TYPES = ["screenshot", "video"] as const;
export const CAPTURE_DEVICES = ["desktop", "mobile"] as const;
export const MIN_VIDEO_SECONDS = 10;
export const MAX_VIDEO_SECONDS = 60;
export const DEFAULT_VIDEO_SECONDS = 30;

function isHttpUrl(value: string): boolean {
  if (value.length > 2048) return false;
  try {
    const u = new URL(value);
    return u.protocol === "http:" || u.protocol === "https:";
  } catch {
    return false;
  }
}

export const captureSchema = z
  .object({
    title: z
      .string("Informe o título do registro.")
      .trim()
      .min(1, "Informe o título do registro.")
      .max(120, "O título deve ter no máximo 120 caracteres."),
    url: z
      .string("Informe o endereço do site.")
      .trim()
      .min(1, "Informe o endereço do site.")
      .refine(isHttpUrl, "Use um endereço http ou https de até 2048 caracteres."),
    type: z.enum(CAPTURE_TYPES, "Escolha o tipo de captura."),
    device: z.enum(CAPTURE_DEVICES, "Escolha o dispositivo."),
    duration: z.string().trim().optional(),
    notes: z.string().trim().max(500, "As observações devem ter no máximo 500 caracteres.").optional(),
  })
  .transform((v, ctx) => {
    let durationSeconds: number | undefined;
    if (v.type === "video") {
      durationSeconds = v.duration ? Number(v.duration) : DEFAULT_VIDEO_SECONDS;
      if (!Number.isInteger(durationSeconds) || durationSeconds < MIN_VIDEO_SECONDS || durationSeconds > MAX_VIDEO_SECONDS) {
        ctx.addIssue({
          code: "custom",
          path: ["duration"],
          message: `A duração vai de ${MIN_VIDEO_SECONDS} a ${MAX_VIDEO_SECONDS} segundos.`,
        });
        return z.NEVER;
      }
    }
    return {
      title: v.title,
      url: v.url,
      type: v.type,
      device: v.device,
      notes: v.notes || undefined,
      durationSeconds,
    };
  });
