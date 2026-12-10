# ADR-025 – Provedor PIX sandbox e dados de faturamento sem CPF em claro

- Status: Aceita
- Data: 2026-11-19
- Afeta: ADR-013 (pagamento por serviço externo), ADR-024 (cifragem do CPF)

## Contexto

O REQ05 do Documento de Requisitos (comprar créditos) foi antecipado para a Sprint 1. A compra tem três passos: escolher o pacote, informar os dados de faturamento e pagar. A ADR-013 decide por um checkout transparente com PIX por um serviço externo, que guarda os dados de pagamento. O ambiente da Sprint 1 não tem credenciais de nenhum provedor (Mercado Pago, Asaas ou Efí), e a demonstração precisa do fluxo completo. O Apêndice A pede o CPF entre os dados da compra, e a ADR-024 já trata o CPF como dado que não fica em claro no banco.

## Desvio em relação ao documento original

- **Previsto:** pagamento por API externa com QR Code ou PIX copia-e-cola ("Estruturação do Veridit", seção 5 e 4.2.2).
- **No repositório:** a cobrança passa pela porta `PaymentProvider` (`services/payment/src/payment_service/ports.py`). Na Sprint 1 o único adapter é o `SandboxPixProvider` (`adapters/sandbox_provider.py`). Ele gera um copia-e-cola no formato BR Code, com CRC16, e o QR Code em SVG, sem cobrar nada. A confirmação vem do botão "Simular pagamento" (`POST /api/orders/{id}/simulate-payment`), que só existe com `PAYMENT_PROVIDER=sandbox`.
- **Motivação:** entregar o REQ05 de ponta a ponta sem credenciais de produção, mantendo o ponto de troca para o provedor real (#23).

## Decisão

1. O pagamento fica atrás de `PaymentProvider`. Trocar o sandbox pelo provedor real é escolher outro adapter em `main.py` pela variável `PAYMENT_PROVIDER`, sem mudar casos de uso (DIP).
2. A confirmação (`ConfirmPayment`) é a mesma para o sandbox e para o webhook do provedor real (#23): pedido `pending → paid` e crédito no ledger na mesma transação, idempotente.
3. Os dados de faturamento do Apêndice A ficam no pedido (`orders.billing_*`), **com o CPF só mascarado** (`***.982.247-**`). O CPF completo existe apenas em memória e vai ao provedor, que é quem guarda os dados de pagamento (ADR-013).

## Consequências (positivas / negativas)

- (+) O REQ05 é demonstrável inteiro, com o mesmo contrato de API que o provedor real vai usar.
- (+) O banco do Veriditi não guarda CPF de faturamento em claro nem precisa de uma segunda chave de cifra.
- (−) Nenhum dinheiro real circula até a #23. A tela avisa "Ambiente de demonstração" quando o provedor é o sandbox.
- (−) Uma nota fiscal futura que precise do CPF completo terá de buscá-lo no provedor ou no perfil (auth), e não no pedido.

## Atualização (2026-12-10, #23): Mercado Pago ao lado do sandbox

O provedor real entra como segundo adapter da mesma porta, escolhido por `PAYMENT_PROVIDER=mercadopago`; o sandbox segue como padrão e o `simulate-payment` continua só nele. Decisões:

1. **`MercadoPagoProvider`** (`adapters/mercadopago_provider.py`): `POST /v1/payments` com `payment_method_id: "pix"`, `X-Idempotency-Key` = id do pedido e `external_reference` = `<tenant>:<pedido>`; `GET /v1/payments/{id}` para consultar. Valor em reais sempre via `Decimal`, nunca `float`. O CPF não vai ao provedor nesta fase (só o e-mail do pagador), o que corrige a previsão do item 3 da Decisão acima.
2. **Webhook assinado** (`POST /webhooks/payments/{provider}`, público no gateway): confere o HMAC-SHA256 do manifesto `id:<data.id>;request-id:<x-request-id>;ts:<ts>;` em tempo constante, recusa `ts` com mais de 5 minutos (replay) e **ignora o corpo**. O aviso só diz qual pagamento mudou; status e valor vêm da consulta. O gateway repassa o `x-request-id` do provedor como `x-provider-request-id`, porque ele sempre troca o `x-request-id` pelo próprio e o do provedor faz parte do manifesto assinado.
3. **Fila durável sem fila nova:** a tabela `payment_webhook_events` (uma linha por pagamento, reaberta a cada aviso novo) é a fila. A resposta sai logo (`200`); o processamento roda depois da resposta (`try_defer`) e um reconciliador no `lifespan` refaz, a cada 30 s e com `SKIP LOCKED`, o que ficou pendente (até 10 tentativas por aviso).
4. **Pagamento aprovado de pedido vencido é creditado** (o dinheiro entrou e o vencimento é preguiçoso). A transição `expired|failed → paid` só existe na confirmação do provedor, com a auditoria `payment.order.paid_after_expiry`; usuário e `simulate-payment` continuam sem ela. Estorno automático ficou descartado: exigiria a API de estorno e trabalho manual.
5. **Valor diferente do pedido** falha o pedido sem creditar (`payment.order.amount_mismatch`). **Referência de outro pedido** (o `provider_payment_id` gravado não bate) não credita ninguém (`payment.webhook.reference_mismatch`). `rejected` e `cancelled` falham o pedido pendente; `refunded` de pedido pago só gera auditoria e `log.error` (estorno de crédito fora do escopo).
6. A configuração falha na partida se faltarem token, segredo ou `PUBLIC_BASE_URL`, ou se `ORDER_TTL_MINUTES` for menor que 30 (mínimo do PIX deles).

## Alternativas consideradas

- **Sandbox do Mercado Pago:** exige conta e credenciais de teste no ambiente de cada desenvolvedor e no CI. Entra com a #23.
- **Guardar o CPF cifrado no pedido (como a ADR-024):** duplicaria a gestão de chaves em outro serviço sem uso real na Sprint 1.

## Aceite da equipe arquiteta

| Integrante | Evidência |
|---|---|
| Beatriz Marques dos Santos | Aprovação pelo WhatsApp |
| Danielle Santos de Souza | Aprovação pelo WhatsApp |
| Giovanna Ferrúcio Farani | Aprovação pelo WhatsApp |
| Luiz Antony Duarte Ribeiro | Aprovação pelo WhatsApp |
