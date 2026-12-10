import { describe, expect, it } from "vitest";

import { cnpjDigits, cnpjLiveError, formatCnpjInput } from "@/lib/validation/cnpj";

// Mesmo algoritmo de services/auth/src/auth_service/domain/cnpj.py: os dígitos não divergem
describe("cnpjDigits", () => {
  it.each([
    ["11.222.333/0001-81", "11222333000181"],
    ["11222333000181", "11222333000181"],
    ["1122A333000150", "1122A333000150"],
    ["11.22a.333/0001-50", "1122A333000150"],
  ])("aceita %j", (input, expected) => {
    expect(cnpjDigits(input)).toBe(expected);
  });

  it.each([
    "11.222.333/0001-80",
    "11222333000180",
    "",
    "11222333000",
    "112223330001812",
    "11.222.333/0001-8X",
  ])("recusa %j", (input) => {
    expect(cnpjDigits(input)).toBeNull();
  });

  it.each([null, undefined, 11222333000181, ["11222333000181"]])("recusa o não texto %j", (input) => {
    expect(cnpjDigits(input)).toBeNull();
  });

  it("recusa os 14 caracteres repetidos", () => {
    expect(cnpjDigits("00000000000000")).toBeNull();
  });
});

describe("formatCnpjInput", () => {
  it.each([
    ["", ""],
    ["11", "11"],
    ["11222", "11.222"],
    ["11222333", "11.222.333"],
    ["112223330001", "11.222.333/0001"],
    ["11222333000181", "11.222.333/0001-81"],
    ["11.222.333/0001-81999", "11.222.333/0001-81"],
    ["1122a333000181", "11.22A.333/0001-81"],
  ])("formata %j como %j", (raw, expected) => {
    expect(formatCnpjInput(raw)).toBe(expected);
  });

  it("gera sempre um texto que o validador aceita", () => {
    expect(cnpjDigits(formatCnpjInput("11222333000181"))).toBe("11222333000181");
  });
});

describe("cnpjLiveError", () => {
  it.each([
    ["", false],
    ["", true],
    ["11.222", false],
    ["11.222.333/0001-81", false],
    ["11.222.333/0001-81", true],
  ])("não acusa %j (saiu do campo: %s)", (value, blurred) => {
    expect(cnpjLiveError(value, blurred)).toBeUndefined();
  });

  it("acusa o CNPJ incompleto só depois de sair do campo", () => {
    expect(cnpjLiveError("11.222.333/0001", true)).toBe("Informe os 14 caracteres do CNPJ.");
  });

  it.each([false, true])("acusa dígitos verificadores errados assim que completa (saiu: %s)", (blurred) => {
    expect(cnpjLiveError("11.222.333/0001-80", blurred)).toBe("CNPJ inválido.");
    expect(cnpjLiveError("00000000000000", blurred)).toBe("CNPJ inválido.");
  });
});
