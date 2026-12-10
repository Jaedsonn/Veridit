"use client";

import { useRouter } from "next/navigation";
import { startTransition, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DataTable, type DataTableColumn } from "@/components/ui/data-table";
import { Select } from "@/components/ui/select";
import type { Member } from "@/lib/organizations";
import { ROLES, type Role } from "@/lib/permissions";

import { changeMemberRoleAction, removeMemberAction } from "./actions";

const ROLE_LABELS: Record<Role, string> = { admin: "Admin", member: "Membro" };
const dateFormat = new Intl.DateTimeFormat("pt-BR", { dateStyle: "long", timeZone: "America/Sao_Paulo" });

/**
 * Tabela de membros (#112): `admin` troca o papel e remove direto na linha; os outros só veem
 * a lista. Erros como `last_admin` ficam ligados à linha da pessoa envolvida.
 */
export function MembersTable({
  organizationId,
  members,
  canManage,
}: {
  organizationId: number;
  members: Member[];
  canManage: boolean;
}) {
  const router = useRouter();
  const [pendingId, setPendingId] = useState<number | null>(null);
  const [rowErrors, setRowErrors] = useState<Record<number, string>>({});
  const showEmail = members.some((m) => m.email !== undefined);

  function handleRoleChange(userId: number, role: string) {
    setRowErrors((e) => ({ ...e, [userId]: "" }));
    setPendingId(userId);
    startTransition(async () => {
      const result = await changeMemberRoleAction(organizationId, userId, role as Role);
      setPendingId(null);
      if (!result.ok) {
        setRowErrors((e) => ({ ...e, [userId]: result.message }));
        return;
      }
      router.refresh();
    });
  }

  function handleRemove(userId: number, name: string) {
    if (!confirm(`Remover ${name} da organização?`)) return;
    setRowErrors((e) => ({ ...e, [userId]: "" }));
    setPendingId(userId);
    startTransition(async () => {
      const result = await removeMemberAction(organizationId, userId);
      setPendingId(null);
      if (!result.ok) {
        setRowErrors((e) => ({ ...e, [userId]: result.message }));
        return;
      }
      router.refresh();
    });
  }

  const columns: DataTableColumn<Member>[] = [
    { key: "name", header: "Nome", cell: (m) => <span className="font-medium">{m.name}</span> },
    ...(showEmail ? [{ key: "email", header: "E-mail", cell: (m: Member) => m.email ?? "—" }] : []),
    { key: "added_at", header: "Desde", cell: (m) => dateFormat.format(new Date(m.added_at)) },
    {
      key: "role",
      header: "Papel",
      cell: (m) =>
        canManage ? (
          <Select
            value={m.role}
            disabled={pendingId === m.user_id}
            onChange={(e) => handleRoleChange(m.user_id, e.target.value)}
            className="text-sm"
          >
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {ROLE_LABELS[r]}
              </option>
            ))}
          </Select>
        ) : (
          <Badge variant="neutral">{ROLE_LABELS[m.role]}</Badge>
        ),
    },
    ...(canManage
      ? [
          {
            key: "actions",
            header: "",
            align: "right" as const,
            cell: (m: Member) => (
              <Button
                variant="ghost"
                pending={pendingId === m.user_id}
                onClick={() => handleRemove(m.user_id, m.name)}
              >
                Remover
              </Button>
            ),
          },
        ]
      : []),
  ];

  return (
    <div className="flex flex-col gap-2">
      <DataTable
        caption="Membros da organização"
        columns={columns}
        rows={members}
        getRowKey={(m) => String(m.user_id)}
      />
      {Object.entries(rowErrors).map(
        ([userId, message]) =>
          message && (
            <p key={userId} role="alert" className="text-sm font-medium text-error">
              {message}
            </p>
          ),
      )}
    </div>
  );
}
