# ADR-029 – Dois caminhos de pagamento: PIX na plataforma e redirecionamento para o Mercado Pago (REQ06)

- Status: Proposta
- Data: 2026-12-06
- Afeta: ADR-013 (pagamento por serviço externo), ADR-025 (provedor PIX sandbox)

## Contexto

O REQ06 do Documento de Requisitos ("efetuar pagamento de créditos") diz que o pagamento é feito **pelo Mercado Pago ou pela plataforma do Veridit**, gerando QR Code ou código PIX. A ADR-013 decidiu por um checkout transparente, com as informações de pagamento na interface do Veriditi, e a ADR-025 entregou esse caminho com um provedor sandbox. Ficou em aberto na #70 se "pela plataforma" era só outro nome para o checkout transparente ou um caminho a mais.

## Desvio em relação ao documento original

- **Previsto:** checkout transparente, com o pagamento na interface do Veriditi ("Estruturação do Veridit", ADR-013; seção 4.2.2).
- **No repositório:** o checkout transparente existe com o `SandboxPixProvider` (ADR-025); o provedor real e o webhook estão na #23. O segundo caminho entra com a #115 (back-end) e a #116 (web).
- **Motivação:** atender o REQ06 como escrito, que oferece as duas formas, decisão do dono do produto na #70.

## Decisão

O Veriditi oferece **dois caminhos de pagamento**, escolhidos pela pessoa na etapa de faturamento:

1. **PIX na plataforma (padrão):** QR Code e PIX copia-e-cola exibidos dentro do Veriditi, como hoje (ADR-013, ADR-025).
2. **Pagar no Mercado Pago:** o pedido cria uma *preference* no Mercado Pago (Checkout Pro) e a pessoa é redirecionada para a página de pagamento dele; ao terminar, volta para `/creditos/pedidos/{id}`.

Regras comuns aos dois:

- O pedido nasce igual (`POST /api/orders`, com `payment_method: "pix" | "mercadopago"` e a mesma `Idempotency-Key`), e o valor vem sempre do pacote no banco.
- A confirmação é **só pelo webhook** assinado da #23, com a mesma `ConfirmPayment` idempotente. O retorno do navegador pela `back_url` não credita nada.
- Os dois ficam atrás da porta `PaymentProvider` (DIP). Com `PAYMENT_PROVIDER=sandbox`, o caminho do Mercado Pago aponta para uma página de pagamento simulada, para a demonstração.
- A web só redireciona para endereços do Mercado Pago (ou da página simulada), evitando *open redirect*.

## Consequências (positivas / negativas)

- (+) Atende o REQ06 como o Documento de Requisitos descreve.
- (+) Quem prefere pagar com cartão ou saldo do Mercado Pago tem esse caminho sem que o Veriditi toque nesses dados.
- (+) Uma única confirmação (webhook + `ConfirmPayment`) para os dois caminhos: o crédito continua idempotente.
- (−) Mais escopo na Sprint 2: uma integração a mais com o provedor e uma escolha a mais na tela.
- (−) No redirecionamento, a pessoa sai do Veriditi; se fechar a aba, o pedido fica pendente até o webhook ou até expirar.

## Atualização (2026-12-10, #115): back-end do Checkout Pro

Implementado em cima do webhook da #23 ([ADR-025](0025-provedor-pix-sandbox-e-faturamento.md)):

1. **Contrato:** `OrderCreate.payment_method` (`pix` padrão, `mercadopago`) e `OrderOut.payment_method` e `checkout_url` (esta só enquanto o pedido está `pending`, como o QR). A coluna `orders.payment_method` entra na comparação da chave de idempotência: a mesma chave com outro método é `409`, nunca devolve o pedido antigo.
2. **Porta:** `PaymentProvider.create_checkout` cria uma *preference* (`POST /checkout/preferences`) com um item cujo `unit_price` vem do pacote no banco, `external_reference` = `<tenant>:<pedido>`, `back_urls` para `{PUBLIC_BASE_URL}/creditos/pedidos/{id}`, `auto_return: approved`, `notification_url` e expiração igual à do pedido. O `sandbox_init_point` é usado com `MERCADOPAGO_USE_SANDBOX_CHECKOUT=true`. O sandbox do Veriditi devolve a página simulada `/creditos/pedidos/{id}/pagar-simulado` (#116), que chama o `simulate-payment`.
3. **Confirmação:** a do webhook, sem mudança. O pedido do Checkout Pro nasce sem `provider_payment_id` (o pagamento só existe depois que a pessoa paga); o webhook acha o pedido pelo `external_reference` e grava o id do pagamento na confirmação. Um segundo pagamento diferente para o mesmo pedido cai no `payment.webhook.reference_mismatch`.
4. **Recusa não encerra:** `rejected` e `cancelled` de um pedido `mercadopago` são ignorados (a pessoa pode tentar outro cartão na mesma preference); o pedido vence por tempo ou é creditado quando uma tentativa for aprovada.
5. **Contrato para a web (#116):** redirecionar só para `https://www.mercadopago.com.br`, `https://sandbox.mercadopago.com.br` e a própria origem (página simulada); qualquer outro host é recusado, contra *open redirect*.

## Alternativas consideradas

- **"Pela plataforma" = checkout transparente (um caminho só):** menos escopo e coerente com a ADR-013, mas deixa de fora o pagamento no Mercado Pago que o REQ06 menciona.
- **Só o redirecionamento:** mais simples de integrar, mas abandona o checkout transparente já entregue e aceito (ADR-025).

## Aceite da equipe arquiteta

| Integrante | Evidência |
|---|---|
| Beatriz Marques dos Santos | |
| Danielle Santos de Souza | |
| Giovanna Ferrúcio Farani | |
| Luiz Antony Duarte Ribeiro | |
