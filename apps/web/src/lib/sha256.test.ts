import { describe, expect, it } from "vitest";

import { normalizeSha256, sha256Hex } from "./sha256";

// Vetores do FIPS 180-2
const ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
const EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

describe("sha256Hex", () => {
  it("calcula o hash em hex minúsculo", async () => {
    expect(await sha256Hex(new TextEncoder().encode("abc"))).toBe(ABC);
  });

  it("calcula o hash de um arquivo vazio", async () => {
    expect(await sha256Hex(new ArrayBuffer(0))).toBe(EMPTY);
  });
});

describe("normalizeSha256", () => {
  it("aceita o hash como foi colado", () => {
    expect(normalizeSha256(`  ${ABC.toUpperCase()}\n`)).toBe(ABC);
    expect(normalizeSha256(`sha256:${ABC}`)).toBe(ABC);
    expect(normalizeSha256(`SHA-256 = ${ABC}`)).toBe(ABC);
    expect(normalizeSha256(ABC.replace(/(.{8})/g, "$1 "))).toBe(ABC);
  });

  it("recusa o que não é um SHA-256", () => {
    expect(normalizeSha256("")).toBeNull();
    expect(normalizeSha256(ABC.slice(1))).toBeNull();
    expect(normalizeSha256(`${ABC}0`)).toBeNull();
    expect(normalizeSha256(ABC.replace("a", "g"))).toBeNull();
    expect(normalizeSha256(`md5:${ABC}`)).toBeNull();
  });
});
