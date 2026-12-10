import { describe, expect, it } from "vitest";

import { addMemberSchema, organizationSchema } from "@/lib/validation/organizations";

describe("organizationSchema", () => {
  const base = { cnpj: "11.222.333/0001-81", legalName: " Escritório Silva Ltda ", tradeName: "" };

  it("normaliza CNPJ e aparas da razão social", () => {
    const r = organizationSchema.safeParse(base);
    expect(r.success).toBe(true);
    if (r.success) {
      expect(r.data.cnpj).toBe("11222333000181");
      expect(r.data.legalName).toBe("Escritório Silva Ltda");
    }
  });

  it("rejeita CNPJ inválido e razão social vazia", () => {
    const r = organizationSchema.safeParse({ ...base, cnpj: "11.222.333/0001-82", legalName: " " });
    expect(r.success).toBe(false);
    if (!r.success) {
      const campos = r.error.issues.map((i) => i.path[0]);
      expect(campos).toContain("cnpj");
      expect(campos).toContain("legalName");
    }
  });
});

describe("addMemberSchema", () => {
  it("aceita e-mail válido com papel conhecido", () => {
    expect(addMemberSchema.safeParse({ email: "ana@example.com", role: "member" }).success).toBe(true);
  });

  it("rejeita papel desconhecido e e-mail inválido", () => {
    expect(addMemberSchema.safeParse({ email: "ana@example.com", role: "viewer" }).success).toBe(false);
    expect(addMemberSchema.safeParse({ email: "x", role: "admin" }).success).toBe(false);
  });
});
