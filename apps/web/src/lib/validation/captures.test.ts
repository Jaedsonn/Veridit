import { describe, expect, it } from "vitest";

import { fieldErrorsOf } from "@/lib/validation/auth";
import { captureSchema } from "@/lib/validation/captures";

const base = { title: " Anúncio ", url: " https://example.com/a ", type: "screenshot", device: "desktop" };

describe("captureSchema", () => {
  it("aceita captura de tela e apara os campos", () => {
    const r = captureSchema.safeParse({ ...base, notes: "" });
    expect(r.success).toBe(true);
    if (r.success) {
      expect(r.data).toMatchObject({ title: "Anúncio", url: "https://example.com/a", type: "screenshot" });
      expect(r.data.durationSeconds).toBeUndefined();
      expect(r.data.notes).toBeUndefined();
    }
  });

  it("vídeo usa 30 s por padrão e respeita 10–60 s", () => {
    const padrao = captureSchema.safeParse({ ...base, type: "video" });
    expect(padrao.success && padrao.data.durationSeconds).toBe(30);
    for (const duration of ["9", "61", "abc", "12.5"]) {
      const r = captureSchema.safeParse({ ...base, type: "video", duration });
      expect(r.success).toBe(false);
      if (!r.success) expect(fieldErrorsOf(r.error).duration).toBeTruthy();
    }
    expect(captureSchema.safeParse({ ...base, type: "video", duration: "60" }).success).toBe(true);
  });

  it("rejeita título vazio e endereço que não é http(s)", () => {
    const r = captureSchema.safeParse({ ...base, title: " ", url: "ftp://example.com" });
    expect(r.success).toBe(false);
    if (!r.success) {
      const errors = fieldErrorsOf(r.error);
      expect(errors.title).toBeTruthy();
      expect(errors.url).toBeTruthy();
    }
  });

  it("limita as observações a 500 caracteres", () => {
    expect(captureSchema.safeParse({ ...base, notes: "x".repeat(501) }).success).toBe(false);
  });
});
