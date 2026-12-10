const MERCADOPAGO_HOST = /(^|\.)mercadopago\.com(\.[a-z]{2})?$/i;
const SIMULATED_PATH = /^\/creditos\/pedidos\/[0-9a-f-]{36}\/pagar-simulado$/i;

/**
 * Para onde mandar a pessoa depois de criar o pedido no Mercado Pago (#116). Só passa:
 * - `https` num domínio do Mercado Pago; ou
 * - a página simulada da própria web (sandbox), devolvida como caminho relativo, sem confiar no host.
 * Qualquer outro endereço vira `null`: nunca redirecionamos para um destino vindo do servidor sem checar.
 */
export function safeCheckoutRedirect(checkoutUrl: string | null | undefined): string | null {
  if (!checkoutUrl) return null;
  let url: URL;
  try {
    url = new URL(checkoutUrl);
  } catch {
    return null;
  }
  if (SIMULATED_PATH.test(url.pathname) && !url.search && !url.hash) return url.pathname;
  if (url.protocol === "https:" && !url.username && !url.password && MERCADOPAGO_HOST.test(url.hostname)) {
    return url.toString();
  }
  return null;
}
