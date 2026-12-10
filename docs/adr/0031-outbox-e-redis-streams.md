# ADR-031 – Outbox transacional e Redis Streams para auditoria e e-mails

- Status: Proposta
- Data: 2026-12-10
- Substitui: [ADR-016](0016-comunicacao-interna-http-fire-and-forget.md)
- Afeta: ADR-001 (auditoria imutável), ADR-003 (falha isolada), ADR-005, ADR-012, ADR-013

## Contexto

A ADR-016 aceitou, só para a Sprint 1, que um evento de auditoria ou um e-mail pudesse se perder: a chamada HTTP sai depois da resposta e, se o monitoring ou o notification estiver fora do ar, o evento fica apenas no log do produtor (`audit_fallback=true`). Isso enfraquece a ADR-001, e os eventos de dinheiro do payment (`order.paid`, `credits.credited`, débito, estorno) são os que menos podem sumir. A issue #37 pede a troca por outbox + Redis Streams.

## Desvio em relação ao texto da issue

- **Previsto:** a issue #37 e o épico #40 citam o Redis Streams como "ADR-020".
- **No repositório:** o número 020 já é do #41 (banco compartilhado). Esta ADR recebe o 031, o próximo livre.

## Decisão

1. **Outbox por produtor.** Cada produtor (auth, payment, capture, storage, notification) tem uma tabela `<serviço>_outbox` no próprio schema, com `event_id` único, `stream`, `payload` JSON, `published_at` e `attempts`. O usuário de runtime tem `SELECT, INSERT, UPDATE, DELETE` só nela.
2. **Relay no processo do produtor.** Um laço de 1 s lê até 100 linhas não publicadas (`ORDER BY id`, `FOR UPDATE SKIP LOCKED`), faz `XADD <stream> MAXLEN ~ 100000` e marca `published_at`. Duas réplicas não publicam a mesma linha. Falhou o Redis: a linha fica e a ordem é mantida. Linhas publicadas há mais de 7 dias são apagadas em lotes.
3. **Streams.** `events.audit` (consumido pelo monitoring, grupo `monitoring`) e `events.notifications` (notification, grupo `notification`).
4. **Consumidor idempotente.** `XREADGROUP`, mesmo caso de uso dos endpoints `POST /internal/events` e `/internal/notifications` (que continuam), `XACK` só depois da escrita; duplicado (`event_id` / `idempotency_key`) é confirmado sem erro. A cada 30 s, `XAUTOCLAIM` das mensagens paradas há mais de 60 s. Acima de 5 entregas, a mensagem vai para `<stream>.dlq` com o erro e é confirmada no original. `scripts/dlq_replay.py` devolve as mensagens ao stream.
5. **D3 – dinheiro na mesma transação.** No payment, os 4 eventos de dinheiro entram na outbox na transação do crédito/débito (`UnitOfWork.outbox`): se a transação desfaz, o evento some junto; se comita, ele está no banco. Os demais eventos usam uma transação curta própria.
6. **Fallback.** Se a escrita na outbox falhar, o logger cai para o HTTP da ADR-016 (nenhum evento é descartado por causa da outbox).
7. **Chave de reversão.** `EVENTS_TRANSPORT=outbox|http` (padrão `outbox`). Com `outbox`, `REDIS_URL` é obrigatório.
8. **Alarme.** Linha mais antiga não publicada há mais de 5 min vira `log.error("outbox_stale")`.

## Consequências

- (+) Auditoria e e-mails sobrevivem à queda do monitoring, do notification, do Redis e do próprio produtor; a entrega é *at-least-once* com consumidor idempotente.
- (+) O monitoring continua serializando a cadeia de hash na cabeça travada: a ordem de ingestão vem do consumo, e a cadeia continua válida.
- (−) **O payload do e-mail passa a ficar em repouso** na tabela de outbox (até 7 dias após publicado) e no stream (`MAXLEN ~ 100000`, com AOF): códigos de verificação, links de redefinição e dados do comprovante. O Redis do compose não tem senha. Mitigações: rede interna sem porta publicada, retenção curta e, como evolução, exigir `requirepass` e TLS no Redis e criptografar o `data` dos templates sensíveis.
- (−) Um relay parado deixa eventos acumulados; o alarme de 5 min e o atraso em `/health/services` cobrem isso.
- (−) Nova dependência operacional (Redis já existia, para a fila do capture); o monitoring e o notification passam a depender do Redis para consumir.

## Alternativas consideradas

- **RabbitMQ:** roteamento e ack nativos, mas é mais um serviço para operar; o Redis já está no compose.
- **Kafka:** retenção e reprocessamento melhores, custo operacional desproporcional ao volume.
- **HTTP com retentativas (manter a ADR-016):** não sobrevive à queda do produtor entre o commit e o envio.
- **CDC (Debezium):** evita o relay, mas exige binlog e infraestrutura nova.

## Aceite da equipe arquiteta

Pendente: registrar a evidência de cada integrante antes de trocar o Status para Aceita.
