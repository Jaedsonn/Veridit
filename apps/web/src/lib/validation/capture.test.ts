import { describe, expect, it } from "vitest";

import { captureSchema } from "./capture";

const capture = {
  title: "Registro de teste",
  url: "https://example.com/documento",
  type: "screenshot",
  device: "desktop",
  notes: "",
};

describe("captureSchema", () => {
  it("aceita captura de tela sem duração e normaliza o título", () => {
    const data = captureSchema.parse({ ...capture, title: " Registro de teste " });
    expect(data.title).toBe("Registro de teste");
    expect(data.duration).toBeUndefined();
  });

  it.each(["", "  "])("exige título do registro", (title) => {
    expect(captureSchema.safeParse({ ...capture, title }).success).toBe(false);
  });

  it.each(["ftp://example.com", "javascript:alert(1)", "example.com"])("recusa endereço inválido: %s", (url) => {
    expect(captureSchema.safeParse({ ...capture, url }).success).toBe(false);
  });

  it.each(["", "9", "61", "10.5"])("recusa duração inválida de vídeo: %s", (duration) => {
    expect(captureSchema.safeParse({ ...capture, type: "video", duration }).success).toBe(false);
  });

  it.each(["10", "60"])("aceita duração de vídeo no limite: %s", (duration) => {
    expect(captureSchema.safeParse({ ...capture, type: "video", duration }).success).toBe(true);
  });
});
