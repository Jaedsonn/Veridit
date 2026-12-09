# ADR-027 – Adição das organizações no banco de dados

- Status: Aceita
- Data: 2026-12-01
- Afeta: ADR-020 (Banco Central compartilhado com posse por serviço e privilégio mínimo), ADR-026 (Bancos de dados com organizações e papéis)

## Contexto

Dada uma nova demada que surgiu onde o cliente necessitava de isolamento de informações a nível de banco de dados por organizações, essa ADR permite um novo formato de banco de dados onde é necessário particionar o banco por `tenants`, garantindo isolamento pedido pelo cliente.

## Desvio em relação ao documento original

- **Previsto:** Banco de dados central com usuários, registro de conteúdos, pacotes/créditos e outros; acessado por autenticação, pagamento, captura e armazenamento (seção 4.1; ADR-010).
- **No repositório:** A modelagem do banco de dados será alterada para utilizar o modelo de banco e tabelas compartilhadas. O plano presente em docs/banco-de-dados.md será alterado.
- **Motivação:** Quando uma query roda com um tenant_id, o banco ignora todas as outras partições e lê apenas o pedaço referente àquela organização, tornando a consulta mais rápida.

## Decisão

- Separação de tenants a nível de banco de dados
- Mudança na modelagem inicial do banco
- Novo schema de grants por tabela

## Consequências (positivas / negativas)

- (+) Cada organização ganha uma partição exclusiva, e usuários individuais são agrupados por hash
- (+) Possibilita o sub-particionamento dentro das tabelas
- (-) Aumento da complexidade das operações no banco de dados

## Limitações conhecidas

- **Exigência 3 do cliente:** instituições públicas não devem ter os dados no mesmo banco de outras organizações. A partição por `tenant_id` separa os dados **dentro do mesmo banco** (`veriditi`), com isolamento lógico (filtro por `tenant_id` em toda consulta, RNF09) e físico só no nível da partição. Isso **não cumpre a letra** da exigência. Fica como limitação conhecida, a confirmar com o cliente (registrado em 2026-12-06, #98).
- O esquema de partição escolhido na #101 (`HASH`, abaixo) **agrupa** tenants na mesma partição: a "partição exclusiva por organização" desta ADR **não ocorre**. Ver o detalhamento abaixo e `docs/banco-de-dados.md` §15.

## Alternativas consideradas

Não implementar as mudanças propostas devido ao tempo, mas descartada para tentar implementar tudo.

## Detalhamento: esquema de partição (#101)

Escolha validada num MySQL 8.4.13 descartável; o script e a saída completa estão em `docs/spikes/101-particionamento-tenant.sql` e `.md`. As regras do MySQL citadas vêm do manual 8.4 (*Partitioning*: limitações, chaves únicas, gerência de HASH e poda).

### Decisão

- **`PARTITION BY HASH(tenant_id) PARTITIONS 8`** em `credit_ledger`, `orders`, `captures` e `evidences`. A cláusula, o N e os helpers moram em `veriditi_common.tenant_partitioning`; as migrations das #107 (payment) e #109 (capture, storage) aplicam o `ALTER` com ele. A #101 não altera nenhuma tabela de produção, porque o `tenant_id` só nasce nessas issues.
- **Não particionam:** `credit_wallets` (1 linha por tenant, PK `tenant_id`), `tenants` e subtipos, `credit_packages`, e `evidence_files`.
- **`evidence_files`** fica sem `tenant_id` e sem FK para `evidences` (a FK seria erro 1506): o `evidence_id` vira referência lógica, com `INDEX (evidence_id)`, e a integridade fica no código do storage. O `INDEX (sha256)` da verificação pública (RF17) continua, e como a tabela não é particionada ele é **uma** sonda.
- **Chaves:** PK `(tenant_id, id)` + `INDEX (id)` (o `AUTO_INCREMENT` exige índice com a coluna na 1ª posição, erro 1075); toda UNIQUE começa por `tenant_id` (erro 1503), então a idempotência passa a valer por tenant; `evidences` troca `UNIQUE (capture_id)` por `(tenant_id, capture_id)`.
- **`id` UUID** (`orders`, `captures`, `evidences`: `CHAR(36)`, sem `AUTO_INCREMENT`): a PK vira `(tenant_id, id)` e o `UNIQUE (id)` sozinho é impossível (erro 1503). Quem busca por `id` sem tenant (verificação pública da prova, RF17) usa um `INDEX (id)` **comum**, que o MySQL aceita e que custa uma sonda por partição; a unicidade do UUID deixa de ser garantida pelo banco e passa a depender da geração (UUID v4) e da UNIQUE `(tenant_id, …)` de cada tabela.
- **FKs saem** das tabelas particionadas e de quem as referencia (erro 1506): `credit_ledger` → `credit_wallets`, `orders` → `credit_packages`. A integridade fica no código, com teste de reconciliação (#107).
- **O `AUTO_INCREMENT` é da tabela, não do tenant:** o `id` é único e cresce globalmente; o cursor `WHERE tenant_id = :t AND id < :c` continua ordenado.

### Por que HASH e não RANGE com `SUBPARTITION BY HASH` nem LIST

- A poda funciona nos dois: `EXPLAIN` com `WHERE tenant_id = :t`, pela PK e pela UNIQUE mostra **uma** partição (spike, casos A1 a A4 e B1 a B5).
- RANGE por faixa (pessoal < 10^15 <= organização) só separa os **dois grupos**; dentro de cada um o `SUBPARTITION BY HASH` agrupa tenants do mesmo jeito. Custa 16 partições e um DDL mais complexo, sem dar partição exclusiva.
- Partição exclusiva exige uma partição RANGE/LIST **por tenant**, e um `INSERT` de tenant sem partição falha (erro 1526). O tenant pessoal nasce em todo cadastro; manter uma partição por pessoa estoura o teto de 8192 partições por tabela e o DDL entraria no caminho do cadastro. Só valeria para organizações, com rotina em `create_organization` (#104).
- **N = 8** é o valor do §15 e basta para o volume do projeto. Mudar N depois (`ADD PARTITION`/`COALESCE PARTITION`) **copia a tabela inteira** (2,2 s e 1,7 s para 200 mil linhas no spike; cresce com o volume) e não aceita `LOCK=NONE` (erro 1845); `REORGANIZE` não serve a HASH (erro 1510). Por isso N se decide na criação e muda só em janela de manutenção, com o usuário de migração.

### Consequências

- **A exigência 3 do cliente continua não cumprida:** com HASH, tenants dividem partição (tenant 1 e 9 caem na mesma, com 8) e todas moram no mesmo banco `veriditi`. O isolamento é lógico (`tenant_id` em toda consulta, RNF09); a partição só reduz o que cada consulta lê. A confirmação com o cliente segue pendente (§Limitações).
- **Rotina de partição por organização: não se aplica ao esquema escolhido.** HASH não tem partição a criar por organização nova; a #104 não chama rotina nenhuma. Se um dia o cliente exigir partição exclusiva, a troca para LIST/RANGE por organização é uma nova decisão, com rotina idempotente e auditada.
- **Consulta sem `tenant_id` lê as 8 partições:** o webhook do PIX por `provider_payment_id`, "minhas provas" por `created_by_user_id` e o cursor só por `id`. No spike (1 milhão de linhas, tudo em memória) a diferença de latência não aparece (2 mil buscas: 79 ms sem tenant e 115 ms com tenant, dentro do ruído), mas o custo cresce com N e com disco frio. Mitigações, por ordem de preferência: (1) o `tenant_id` no `external_reference` enviado ao provedor (#108); (2) uma tabela de roteamento não particionada `provider_payment_id → tenant_id`, que faz **uma** sonda (medida: 22 ms contra 79 ms nas mesmas 2 mil buscas); (3) aceitar a varredura das 8 sondas, que é limitada.
- **Poda só com igualdade ou lista:** `BETWEEN` e faixas só podam se cobrirem menos valores que partições (o manual 8.4 dá o mesmo limite). As consultas do projeto usam `tenant_id = :t`.
- **Grants:** `ALTER ... PARTITION` exige `ALTER` (e `DROP` para `TRUNCATE`/`DROP PARTITION`); só o `migrator` os tem. O usuário de runtime fica com `SELECT/INSERT/UPDATE/DELETE` (a lista fechada em `veriditi_common.migrations`), e o GRANT por tabela sobrevive ao `ALTER ... PARTITION`.
- **Migração de tabela com dados:** num `ALTER` só (troca de PK, UNIQUE, índices, `DROP FOREIGN KEY` e `PARTITION BY`, esse último sem vírgula antes). Ele copia a tabela e bloqueia escrita: 1,4 s para 200 mil linhas. O downgrade é `REMOVE PARTITIONING`.
