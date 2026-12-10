import { describe, expect, it } from "vitest";

import { safeCheckoutRedirect } from "@/lib/checkout-url";

const ID = "3f1c2d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f";

describe("safeCheckoutRedirect", () => {
  it("aceita https em domínios do Mercado Pago", () => {
    const url = "https://www.mercadopago.com.br/checkout/v1/redirect?pref_id=123";
    expect(safeCheckoutRedirect(url)).toBe(url);
    expect(safeCheckoutRedirect("https://sandbox.mercadopago.com/x")).toBe("https://sandbox.mercadopago.com/x");
  });

  it("devolve a página simulada do sandbox como caminho relativo", () => {
    expect(safeCheckoutRedirect(`http://localhost:3000/creditos/pedidos/${ID}/pagar-simulado`)).toBe(
      `/creditos/pedidos/${ID}/pagar-simulado`,
    );
  });

  it("recusa outros hosts, http, credenciais embutidas e domínios parecidos", () => {
    for (const url of [
      "https://evil.example/mercadopago.com",
      "https://mercadopago.com.evil.example/x",
      "https://notmercadopago.com/x",
      "http://www.mercadopago.com.br/x",
      "https://user:pass@www.mercadopago.com.br/x",
      `https://evil.example/creditos/pedidos/${ID}/pagar-simulado?next=//evil`,
      "//evil.example/x",
      "javascript:alert(1)",
      "not a url",
    ]) {
      expect(safeCheckoutRedirect(url)).toBeNull();
    }
    expect(safeCheckoutRedirect(null)).toBeNull();
  });
});
