/**
 * Espelha `veriditi_common.tenancy` (#102): só os dois papéis e as cinco permissões de lá.
 * Os valores das permissões são os mesmos nomes (`"credits:purchase"` etc.), para bater com
 * o que o gateway pode vir a expor no futuro.
 */
export type Role = "admin" | "member";

export const ROLES: readonly Role[] = ["admin", "member"];

export type Permission =
  | "members:manage"
  | "credits:purchase"
  | "credits:view"
  | "evidence:create"
  | "evidence:view";

const ROLE_PERMISSIONS: Record<Role, ReadonlySet<Permission>> = {
  admin: new Set([
    "members:manage",
    "credits:purchase",
    "credits:view",
    "evidence:create",
    "evidence:view",
  ]),
  member: new Set(["credits:view", "evidence:create", "evidence:view"]),
};

export function can(role: Role, permission: Permission): boolean {
  return ROLE_PERMISSIONS[role].has(permission);
}
