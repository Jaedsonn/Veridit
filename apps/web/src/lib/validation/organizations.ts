import { z } from "zod";

import { ROLES } from "@/lib/permissions";
import { emailSchema } from "@/lib/validation/auth";
import { cnpjDigits } from "@/lib/validation/cnpj";

/** Criação de organização (#104, RF23): CNPJ, razão social e nome fantasia opcional. */
export const organizationSchema = z.object({
  cnpj: z
    .string("Informe o CNPJ.")
    .trim()
    .min(1, "Informe o CNPJ.")
    .refine((v) => cnpjDigits(v) !== null, "CNPJ inválido.")
    .transform((v) => cnpjDigits(v) ?? ""),
  legalName: z
    .string("Informe a razão social.")
    .trim()
    .min(1, "Informe a razão social.")
    .max(150, "A razão social deve ter no máximo 150 caracteres."),
  tradeName: z
    .string()
    .trim()
    .max(120, "O nome fantasia deve ter no máximo 120 caracteres.")
    .optional(),
});

/** Adição de membro já com conta ativa (#104): convite por e-mail está fora do escopo. */
export const addMemberSchema = z.object({
  email: emailSchema,
  role: z.enum(ROLES, "Escolha o papel."),
});
