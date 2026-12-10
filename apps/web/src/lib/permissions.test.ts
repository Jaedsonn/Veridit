import { describe, expect, it } from "vitest";

import { can, type Permission } from "@/lib/permissions";

const ALL_PERMISSIONS: Permission[] = [
  "members:manage",
  "credits:purchase",
  "credits:view",
  "evidence:create",
  "evidence:view",
];

describe("can", () => {
  it("admin tem todas as permissões", () => {
    for (const permission of ALL_PERMISSIONS) {
      expect(can("admin", permission)).toBe(true);
    }
  });

  it("member não compra créditos nem gerencia membros", () => {
    expect(can("member", "members:manage")).toBe(false);
    expect(can("member", "credits:purchase")).toBe(false);
  });

  it("member vê créditos e provas", () => {
    expect(can("member", "credits:view")).toBe(true);
    expect(can("member", "evidence:create")).toBe(true);
    expect(can("member", "evidence:view")).toBe(true);
  });
});
