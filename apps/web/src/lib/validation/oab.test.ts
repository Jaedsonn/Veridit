import { describe, expect, it } from "vitest";

import { OAB_SITUATIONS, oabBadge, type OabKind, type OabSituation } from "@/lib/validation/oab";

const principal = { kind: "principal" as OabKind, situation: "active" as OabSituation };

describe("oabBadge", () => {
  it("só mostra o selo com verified, active e categoria de advogado", () => {
    expect(oabBadge({ ...principal, status: "verified" })).toEqual({
      label: "Verificada no CNA",
      variant: "success",
    });
    expect(oabBadge({ ...principal, kind: "suplementar", status: "verified" }).label).toBe("Verificada no CNA");
  });

  it("pending e rejected nunca dizem verificada", () => {
    expect(oabBadge({ ...principal, status: "pending" }).label).toBe("Aguardando conferência no CNA");
    expect(oabBadge({ ...principal, status: "rejected" }).label).toBe("Não confirmada");
  });

  it.each([
    ["suspended", "Suspensa"],
    ["licensed", "Licenciada"],
    ["cancelled", "Cancelada"],
    ["transferred", "Transferida"],
  ] as const)("verificada e %s mostra a situação, sem o selo", (situation, label) => {
    expect(oabBadge({ ...principal, situation, status: "verified" })).toEqual({ label, variant: "neutral" });
  });

  it("categoria antiga verificada não ganha o selo", () => {
    for (const kind of ["transitoria", "estagiario"] as const) {
      expect(oabBadge({ kind, situation: "active", status: "verified" }).label).not.toBe("Verificada no CNA");
    }
  });

  it("o selo aparece em uma só combinação de situação", () => {
    const sealed = OAB_SITUATIONS.filter(
      (situation) => oabBadge({ ...principal, situation, status: "verified" }).label === "Verificada no CNA",
    );
    expect(sealed).toEqual(["active"]);
  });
});
