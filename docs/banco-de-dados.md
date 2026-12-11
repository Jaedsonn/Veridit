# Banco de dados do Veriditi

> Contrato único de dados do sistema (issue #41). As issues que criam tabelas seguem este documento: se uma issue divergir, **vale o que está aqui**, e a mudança atualiza este arquivo no mesmo PR.
>
> **Status conferido em:** 2026-12-10 (commit `b8f1700`), com ~90% dos requisitos implementados e 36 migrations ativas em 6 serviços (`auth`, `notification`, `monitoring`, `payment`, `capture` e `storage`).
>
> Decisões registradas em: [ADR-020](adr/0020-banco-central-compartilhado-com-posse-por-servico.md) (posse e privilégio mínimo), [ADR-021](adr/0021-datas-utc-datetime6.md) (datas em UTC), [ADR-022](adr/0022-convencoes-do-modelo-fisico.md) (convenções físicas) e [ADR-023](adr/0023-migrations-por-servico-e-testes-com-mysql.md) (migrations e testes).

## 1. Visão geral

A camada de dados tem **três armazenamentos** (seção 4.1 do documento de arquitetura, ADR-010):

| Armazenamento | Tecnologia | Conteúdo | Quem acessa |
|---|---|---|---|
| **Banco Central** (`veriditi`) | MySQL 8.4, InnoDB | usuários, sessões, OAB, tenants, créditos, pagamentos/webhooks, capturas, provas (metadados), notificações e outbox | auth, notification, payment, capture, storage. Cada um só acessa as **próprias** tabelas |
| **Log Storage** (`veriditi_logs`) | MySQL 8.4, mesmo servidor, outro *database* (ADR-015) | trilha de auditoria imutável (`audit_events`, `audit_chain_head`) | só o monitoring |
| **Object Storage** | MinIO, com Object Lock (ADR-019) | arquivos das provas (imagem, vídeo, HTML, manifest) | só o storage |

Todas as tabelas usam `ENGINE=InnoDB` e `utf8mb4` / `utf8mb4_0900_ai_ci`. Os nomes dos dois bancos são fixos, porque os scripts de init não expandem variáveis em `.sql`.

**Itens previstos no modelo conceitual/lógico não implementados nesta entrega (~10% restante do backlog):** `operational_logs` no `veriditi_logs` (#35 — retenção e limpeza de logs operacionais), a tabela `CAPTURE_PRICES` (preços vêm da configuração do `capture` e ficam em `captures.credits_charged`), o snapshot `CAPTURES.author_oab_*` (#109) e o bucket `log-archive` (#35) com rotina automatizada de dump MySQL no bucket `backups` (#37; há apenas `make backup-evidences` para espelhar `evidences` em `BACKUP_S3_BUCKET` via `docker/minio/backup.sh`).

## 2. Modelo conceitual

- Um **Usuário** se cadastra, verifica o e-mail, configura MFA e abre **Sessões**.
- Um Usuário advogado tem uma ou mais **Inscrições na OAB**, no máximo uma ativa por seccional e uma principal ativa.
- Todo dado de cliente pertence a um **Tenant** (ADR-026): uma **Organização** com vários membros e papéis (`admin`, `member`) ou a **conta pessoal** do usuário. O tenant é pessoa física (identificada pelo CPF do usuário) ou pessoa jurídica (identificada pelo CNPJ). A sessão guarda o tenant ativo.
- Um Usuário faz **Pedidos** de **Pacotes de créditos**; um pedido pago gera **Lançamentos** na **Carteira** de créditos do tenant ativo (só `admin` compra).
- Um Usuário solicita **Capturas** no tenant ativo; cada captura consome créditos da carteira do tenant (lançamento de débito) e, quando concluída, gera uma **Prova**.
- Uma Prova tem um ou mais **Arquivos** (imagem, vídeo, HTML, manifest), cada um com seu **hash SHA-256**, guardados no Object Storage.
- Toda ação gera um **Evento de auditoria**, encadeado por hash no Log Storage.
- Toda notificação enviada fica registrada por **chave de idempotência**, para não ser enviada duas vezes.

## 3. Modelo lógico do Banco Central (`veriditi`)

Linha contínua indica FK dentro do mesmo serviço. Linha tracejada indica **referência lógica**, sem FK: entre serviços (seção 7) ou dentro do serviço quando um dos lados é tabela particionada, porque o InnoDB não aceita FK em tabela particionada (#101). As tabelas da Sprint 1 aparecem com todas as colunas; as da Sprint 2 e as da demanda de organizações (ADR-026, ADR-027), com as colunas que definem o modelo.

**Dono × autor** (#100): `tenant_id` diz **de quem** é o dado: um `TENANTS`, que é pessoa física (`PERSON_TENANTS`, a conta pessoal) ou pessoa jurídica (`ORGANIZATIONS`, com CNPJ); `user_id`, `actor_user_id` e `created_by_user_id` dizem **quem agiu**. Nas tabelas particionadas por `tenant_id` (ADR-027), a PK e toda chave única começam por ele, e a integridade com a tabela de origem fica no código.

```mermaid
erDiagram
  USERS ||--o{ EMAIL_VERIFICATION_CODES : "recebe"
  USERS ||--o{ REFRESH_TOKENS : "abre sessoes"
  USERS ||--o| USER_MFA : "configura"
  USERS ||--o{ MFA_RECOVERY_CODES : "possui"
  USERS ||--o{ MFA_CHALLENGES : "desafia"
  USERS ||--o{ PASSWORD_RESET_TOKENS : "solicita"
  USERS ||--o{ OAB_REGISTRATIONS : "inscrito em"
  OAB_REGISTRATIONS ||--|{ OAB_SITUATION_PERIODS : "historico da situacao"
  OAB_REGISTRATIONS ||..o{ CAPTURES : "snapshot previsto (nao impl.)"
  USERS ||--o| PERSON_TENANTS : "conta pessoal"
  USERS ||--o{ ORGANIZATIONS : "cria"
  USERS ||--o{ ORGANIZATION_MEMBERSHIPS : "participa"
  TENANTS ||--o| PERSON_TENANTS : "subtipo PF"
  TENANTS ||--o| ORGANIZATIONS : "subtipo PJ"
  ORGANIZATIONS ||--|{ ORGANIZATION_MEMBERSHIPS : "tem membros"
  TENANTS |o--o{ REFRESH_TOKENS : "contexto ativo"
  TENANTS ||..o| CREDIT_WALLETS : "tenant (ref logica)"
  TENANTS ||..o{ ORDERS : "tenant (ref logica)"
  TENANTS ||..o{ CAPTURES : "tenant (ref logica)"
  TENANTS ||..o{ EVIDENCES : "tenant (ref logica)"
  USERS ||..o{ ORDERS : "compra (ref logica)"
  USERS ||..o{ CAPTURES : "solicita (ref logica)"
  CREDIT_PACKAGES ||..o{ ORDERS : "e comprado em"
  CREDIT_WALLETS ||..o{ CREDIT_LEDGER : "registra"
  CAPTURE_PRICES ||..o{ CAPTURES : "custo previsto (nao impl.)"
  CAPTURES ||..o| EVIDENCES : "gera"
  EVIDENCES ||..|{ EVIDENCE_FILES : "contem"

  USERS {
    bigint id PK
    varchar email UK
    varchar name
    varchar password_hash
    enum status "pending_verification | active | blocked"
    enum user_type "common | lawyer"
    varbinary cpf_enc "AES-256-GCM (ADR-024)"
    char cpf_hmac UK "HMAC-SHA256 hex"
    datetime email_verified_at
    datetime created_at
    datetime updated_at
  }
  OAB_REGISTRATIONS {
    bigint id PK
    bigint user_id FK
    enum oab_uf "27 seccionais"
    varchar oab_number
    enum oab_kind "principal | suplementar | transitoria | estagiario, imutavel"
    date inscribed_at "data da inscricao na OAB (CNA), nao a da nossa linha"
    enum situation "cache do periodo aberto: active | inactive"
    datetime ended_at "null se e so se active"
    enum status "pending | verified | rejected (checagem no CNA)"
    datetime verified_at
    bigint active_of_user_id "gerada, UK com oab_uf"
    bigint principal_of_user_id UK "gerada, so a principal ativa"
    varchar verified_number "gerada, UK com oab_uf e oab_kind (0009)"
    bigint claim_user_id "gerada, UK reivindicacao (0009)"
    datetime created_at
    datetime updated_at
  }
  OAB_SITUATION_PERIODS {
    bigint id PK
    bigint oab_registration_id FK
    enum situation "active | suspended | licensed | cancelled | transferred"
    datetime valid_from
    datetime valid_to "null no periodo aberto"
    datetime recorded_at "quando conferimos no CNA"
    enum source "cna | manual"
    bigint open_of_registration_id UK "gerada, periodo aberto"
  }
  TENANTS {
    bigint id PK "e o tenant_id do sistema todo"
    enum kind "person | legal_entity (discriminador)"
    datetime created_at
    datetime updated_at
  }
  PERSON_TENANTS {
    bigint tenant_id PK, FK "FK (tenant_id, kind)"
    enum kind "sempre person"
    bigint user_id FK, UK "CPF fica em users"
    datetime created_at
  }
  ORGANIZATIONS {
    bigint tenant_id PK, FK "FK (tenant_id, kind)"
    enum kind "sempre legal_entity"
    char cnpj UK "14, alfanumerico"
    varchar legal_name "razao social, 150"
    varchar trade_name "nome fantasia, 120, null"
    bigint created_by_user_id FK
    datetime created_at
    datetime updated_at
  }
  ORGANIZATION_MEMBERSHIPS {
    bigint organization_id PK, FK "organizations.tenant_id"
    bigint user_id PK, FK
    enum role "admin | member"
    bigint added_by_user_id FK
    datetime created_at
    datetime updated_at
  }
  EMAIL_VERIFICATION_CODES {
    bigint id PK
    bigint user_id FK
    enum purpose "email_verification | mfa"
    char code_hash "HMAC-SHA256 hex"
    tinyint attempts
    datetime expires_at
    datetime consumed_at
    datetime created_at
  }
  REFRESH_TOKENS {
    bigint id PK
    bigint user_id FK
    bigint tenant_id FK "contexto ativo da sessao"
    char token_hash UK "SHA-256 hex"
    char family_id "UUID"
    datetime expires_at
    datetime revoked_at
    enum revoke_reason "rotated | logout | reuse_detected | password_reset | membership_removed"
    varchar created_ip
    varchar user_agent
    datetime created_at
  }
  PASSWORD_RESET_TOKENS {
    bigint id PK
    bigint user_id FK
    char token_hash UK "SHA-256 hex"
    datetime expires_at
    datetime consumed_at
    varchar requested_ip
    datetime created_at
  }
  NOTIFICATIONS_SENT {
    bigint id PK
    varchar idempotency_key UK
    varchar template
    enum status "pending | sent | failed"
    tinyint attempts
    varchar message_id
    datetime created_at
    datetime sent_at
  }
  USER_MFA {
    bigint user_id PK, FK
    varbinary totp_secret_enc
    bigint totp_last_step
    datetime enabled_at
    datetime created_at
    datetime updated_at
  }
  MFA_RECOVERY_CODES {
    bigint id PK
    bigint user_id FK
    char code_hash "UK com user_id, HMAC-SHA256 hex"
    datetime used_at
    datetime created_at
  }
  MFA_CHALLENGES {
    char id PK "UUID = jti do mfa_token"
    bigint user_id FK
    enum purpose "setup | verify"
    tinyint failed_attempts
    datetime expires_at
    datetime consumed_at
    varchar created_ip
    datetime created_at
  }
  CREDIT_PACKAGES {
    int id PK
    varchar code UK
    varchar name
    int credits
    int unit_price_cents
    int price_cents
    bool active
  }
  ORDERS {
    bigint tenant_id PK "particiona (ADR-027)"
    char id PK "UUID"
    bigint user_id "comprador, so admin"
    int package_id "ref logica"
    int credits "snapshot"
    int amount_cents "snapshot"
    enum status "pending | paid | expired | failed"
    varchar provider
    varchar provider_payment_id UK "com tenant_id"
    varchar payment_method "pix | mercadopago (0007, #115)"
    varchar checkout_url "Checkout Pro (0007, #115), null"
    varchar idempotency_key "UK com tenant_id"
  }
  PAYMENT_WEBHOOK_EVENTS {
    bigint id PK
    varchar provider "UK com provider_payment_id (0006, #23)"
    varchar provider_payment_id
    datetime received_at
    datetime processed_at "null enquanto pendente"
    int attempts
    varchar last_error
  }
  CREDIT_WALLETS {
    bigint tenant_id PK "ref logica"
    int balance "CHECK >= 0"
  }
  CREDIT_LEDGER {
    bigint tenant_id PK "particiona (ADR-027)"
    bigint id PK
    bigint actor_user_id "quem agiu"
    int delta
    enum reason "UK com tenant_id e reference_id"
    varchar reference_id
    int balance_after
  }
  CAPTURES {
    bigint tenant_id PK "particiona (ADR-027)"
    char id PK "UUID"
    bigint created_by_user_id "ref logica"
    enum type "screenshot | video"
    enum device "desktop | mobile (0002, #30)"
    tinyint duration_seconds "10..60 no video (0003, #31)"
    varchar title
    varchar url
    enum status "queued | processing | storing | completed | failed"
    int credits_charged
    char evidence_id "ref logica"
    varchar idempotency_key "UK com tenant_id"
    datetime requested_at
  }
  EVIDENCES {
    bigint tenant_id PK "particiona (ADR-027)"
    char id PK "UUID"
    char capture_id UK "com tenant_id"
    bigint created_by_user_id "ref logica"
    char manifest_sha256
    datetime retention_until
    varchar title
    enum capture_source "automatic | interactive (0005, #156)"
    varchar url
    datetime created_at
  }
  EVIDENCE_FILES {
    bigint id PK
    char evidence_id "ref logica"
    enum kind "screenshot | video | html | manifest"
    varchar object_key UK
    varchar version_id
    char sha256
    bigint size_bytes
    varchar content_type
  }
```

`OAB_REGISTRATIONS` (#64) tira a OAB de `users`: um usuário, várias inscrições.

- **Identidade da inscrição:** a OAB numera cada categoria em série própria dentro da seccional; desde a migration `0009` (#64, D-U6), a unicidade `(oab_uf, verified_number, oab_kind)` vale só para a inscrição **verificada**, e `(claim_user_id, oab_uf, oab_number, oab_kind)` impede que a mesma pessoa reivindique duas vezes a mesma inscrição (`oab_kind` não muda por `UPDATE`: mudar de tipo é encerrar a inscrição e criar outra).
- **Dois estados independentes:** `situation` é a situação na OAB (a inscrição vale hoje?) e `status` é a nossa checagem no CNA. O CHECK amarra `situation = 'active'` a `ended_at IS NULL`, e as inscrições encerradas ficam como histórico (ex.: a de estagiário de quem virou advogado na mesma UF).
- **Histórico e snapshot (a pergunta "o autor estava regular quando capturou?"):**
  - `OAB_SITUATION_PERIODS` **não tem DELETE**: cada mudança de situação fecha o período aberto (`valid_to`) e abre outro (`valid_from`). Suspender e reativar não apaga nada, e `oab_registrations.situation` passa a ser só o cache do período aberto. Períodos de uma inscrição não se sobrepõem (garantido pelo caso de uso, com lock na inscrição).
  - `inscribed_at` é a data da inscrição na OAB. `created_at` continua sendo a da nossa linha.
  - **Itens lógicos não implementados em `CAPTURES`:** o snapshot `author_oab_*` em `CAPTURES` (e a consulta ao auth no momento da captura) ficou **fora da #109** e não existe nos models nem nas migrations atuais (§5.12, §15). Da mesma forma, a tabela `CAPTURE_PRICES` permaneceu apenas conceitual no diagrama: os preços vêm de configuração no `capture` (`CAPTURE_PRICE_SCREENSHOT` e `CAPTURE_PRICE_VIDEO`) e o valor cobrado fica gravado em `captures.credits_charged`.
  - Consulta de verificação histórica na OAB: `SELECT 1 FROM oab_situation_periods WHERE oab_registration_id = :id AND situation = 'active' AND valid_from <= :captured_at AND (valid_to IS NULL OR valid_to > :captured_at)`.
- **Regras condicionais por coluna gerada:** o MySQL não tem índice único parcial. `active_of_user_id` vale `user_id` só na inscrição ativa e não rejeitada, e `UNIQUE (active_of_user_id, oab_uf)` permite **uma ativa por seccional**. `principal_of_user_id` faz o mesmo para **uma principal ativa por advogado**. As demais linhas geram `NULL`, que não colide em `UNIQUE`. Como o `UNIQUE (user_id, …)` saiu, a FK de `user_id` tem índice próprio.
- **No caso de uso:** "todo `lawyer` tem ao menos uma inscrição" (antes um CHECK em `users`). A inscrição é da pessoa, não do tenant: sem `tenant_id`.

`TENANTS` é o supertipo do dono dos dados (ADR-026), com dois subtipos exclusivos:

- **`PERSON_TENANTS` (PF):** a conta pessoal. Aponta para `users`, sem copiar o CPF, que continua cifrado num só lugar (ADR-024).
- **`ORGANIZATIONS` (PJ):** escritório ou instituição, com CNPJ (`CHAR(14)` ascii, por causa do CNPJ alfanumérico), razão social e membros com papel em `ORGANIZATION_MEMBERSHIPS`.
- **Exclusividade no banco:** cada subtipo tem `kind` fixo por CHECK e FK composta `(tenant_id, kind) → tenants (id, kind)`, que aponta para `UNIQUE (id, kind)`. Um tenant `person` não ganha linha em `ORGANIZATIONS`, e o `RESTRICT` da FK impede trocar o `kind` de um tenant que já tem subtipo.
- **No caso de uso:** "todo tenant tem exatamente um subtipo" (cadastro cria `tenants` + `person_tenants`; criar organização cria `tenants` + `organizations` + o primeiro `admin`, na mesma transação) e "toda organização mantém ao menos um `admin`".

Os outros serviços só conhecem `tenant_id` (referência lógica a `tenants.id`), que é também a chave de partição (ADR-027). O DDL da OAB está na §5.13 (migration `0008`, #64); o dos tenants, na §5.14 (#103), e o das tabelas de cliente por tenant, na §5.15.

`NOTIFICATIONS_SENT` não se relaciona com `USERS`: ela guarda só o necessário para deduplicar, sem dado pessoal. `PAYMENT_WEBHOOK_EVENTS` (#23, migration `payment 0006`) também não tem `tenant_id` nem FK: funciona como fila durável de avisos do provedor de pagamento (§5.9). Os cinco serviços produtores de eventos (`auth`, `notification`, `payment`, `capture`, `storage`) possuem ainda uma tabela `<serviço>_outbox` idêntica no próprio esquema para o relay via Redis Streams (#37, ADR-031, §13). `EVIDENCE_FILES` herda o tenant da prova pelo `evidence_id` (§5.15) e **não** é particionada (decisão da #101): sem `tenant_id` e sem FK para `EVIDENCES`, que é particionada. O particionamento (`PARTITION BY HASH(tenant_id) PARTITIONS 8`) está na §5.15.

## 4. Modelo lógico do Log Storage (`veriditi_logs`)

```mermaid
erDiagram
  AUDIT_EVENTS ||--o| AUDIT_EVENTS : "prev_hash encadeia (#34)"
  AUDIT_EVENTS {
    bigint id PK
    char event_id UK "UUID do produtor"
    datetime occurred_at "relogio do produtor"
    datetime received_at "relogio do monitoring"
    varchar service
    varchar action
    enum outcome "success | failure"
    bigint tenant_id "ref logica a tenants.id (PF ou PJ), null em evento sem tenant"
    bigint actor_id "ref logica a users.id"
    varchar actor_ip
    char request_id
    varchar resource_type
    varchar resource_id
    json metadata
    char prev_hash "cadeia de hash (#34)"
    char hash UK "cadeia de hash (#34)"
  }
  AUDIT_CHAIN_HEAD {
    smallint id PK "sempre 1, serializa encadeamento"
    bigint last_event_id
    char last_hash
    datetime updated_at
  }
  OPERATIONAL_LOGS {
    bigint id PK "nao implementado (#35)"
    datetime ts
    varchar service
    enum level
    varchar message
    json context
  }
```

`audit_events.tenant_id` diz em qual tenant a ação aconteceu e `actor_id`, quem agiu. Fica nulo nos eventos sem tenant (cadastro, login, falhas sem sessão) e nos produzidos fora de uma requisição (§15). Nos eventos de organização e de membros, o `tenant_id` é a **organização** (o tenant ativo do ator ainda pode ser o pessoal); no `auth.session.context_switched`, o tenant de destino. Como as duas colunas são referências lógicas a outro banco, não há FK (ADR-015). `AUDIT_CHAIN_HEAD` (#34) mantém o cursor travado da cadeia; já `OPERATIONAL_LOGS` (#35) permanece apenas como entidade lógica prevista, não implementada nesta entrega.

## 5. Modelo físico da Sprint 1 (DDL final)

Este é o DDL base que as migrations iniciais de cada serviço produzem, atualizado com as colunas aditivas das entregas seguintes (o delta multi-tenant está consolidado na §5.15 e a tabela `<serviço>_outbox`, na §13). Os nomes de constraint e de índice vêm da `naming_convention` (seção 9). No código, os models usam os tipos de `veriditi_common.db_types`, e as migrations descrevem o tipo físico explícito.

### 5.1 `veriditi.users` (dono: auth)

```sql
CREATE TABLE users (
  id                BIGINT       NOT NULL AUTO_INCREMENT,
  email             VARCHAR(255) NOT NULL,
  name              VARCHAR(120) NOT NULL,
  password_hash     VARCHAR(255) NOT NULL,
  status            ENUM('pending_verification','active','blocked') NOT NULL DEFAULT 'pending_verification',
  email_verified_at DATETIME(6)  NULL,
  created_at        DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at        DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  user_type         ENUM('common','lawyer') NOT NULL,
  cpf_enc           VARBINARY(64) NOT NULL,
  cpf_hmac          CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  oab_number        VARCHAR(6) CHARACTER SET ascii COLLATE ascii_bin NULL,
  oab_uf            ENUM('AC','AL','AP','AM','BA','CE','DF','ES','GO','MA','MT','MS','MG','PA',
                         'PB','PR','PE','PI','RJ','RN','RS','RO','RR','SC','SP','SE','TO') NULL,
  oab_kind          ENUM('principal','suplementar','transitoria') NULL,
  CONSTRAINT pk_users PRIMARY KEY (id),
  CONSTRAINT uq_users_email UNIQUE (email),
  CONSTRAINT uq_users_cpf_hmac UNIQUE (cpf_hmac),
  -- uq_users_oab_uf_oab_number (oab_uf, oab_number): criado na 0006, retirado na 0008 (#64)
  CONSTRAINT ck_users_active_requires_verified CHECK (status <> 'active' OR email_verified_at IS NOT NULL),
  CONSTRAINT ck_users_oab_matches_type CHECK (
    (user_type = 'lawyer' AND oab_number IS NOT NULL AND oab_uf IS NOT NULL AND oab_kind IS NOT NULL)
    OR (user_type = 'common' AND oab_number IS NULL AND oab_uf IS NULL AND oab_kind IS NULL))
);
```

As colunas de `user_type` em diante vêm da migration `0006` (#60), que as acrescenta depois de `updated_at`.

| Coluna | Tipo | Nulo | Padrão | Descrição | PII |
|---|---|---|---|---|---|
| `id` | BIGINT | não | auto | Identificador interno | não |
| `email` | VARCHAR(255) | não | — | E-mail normalizado pela aplicação (trim + minúsculas, #7) | **sim** |
| `name` | VARCHAR(120) | não | — | Nome exibido | **sim** |
| `password_hash` | VARCHAR(255) | não | — | String PHC do Argon2id (#7). Nunca a senha | não |
| `status` | ENUM | não | `pending_verification` | `blocked` substitui a exclusão (seção 9). `active` exige `email_verified_at` preenchido (`ck_users_active_requires_verified`, #7) | não |
| `email_verified_at` | DATETIME(6) | sim | — | Quando o código foi confirmado (#8). Obrigatório com `status = 'active'` (CHECK) | não |
| `created_at` | DATETIME(6) | não | agora (UTC) | Cadastro | não |
| `updated_at` | DATETIME(6) | não | agora (UTC) | Atualizado pelo banco (`ON UPDATE`) e pela aplicação (`onupdate=utcnow`) | não |
| `user_type` | ENUM | não | — | `common` ou `lawyer`, escolhido no cadastro e imutável (`PATCH /me` ignora, #60) | não |
| `cpf_enc` | VARBINARY(64) | não | — | CPF cifrado com AES-256-GCM: versão (1 byte), nonce (12), cifra (11) e tag (16), 40 bytes ([ADR-024](adr/0024-cifragem-do-cpf.md)). Só o auth decifra, e só para o `/me` mascarar | **sim** (cifrado) |
| `cpf_hmac` | CHAR(64) ascii | não | — | HMAC-SHA256 dos 11 dígitos com `CPF_HMAC_KEY`: índice do UNIQUE, sem o CPF em claro. Sem a chave não dá para montar o dicionário de CPFs | **sim** (pseudônimo) |
| `oab_number` | VARCHAR(6) ascii | sim | — | 1 a 6 dígitos, sem zeros à esquerda (`001234` e `1234` são a mesma inscrição). Só advogado | não (dado público do CNA) |
| `oab_uf` | ENUM (27 UFs) | sim | — | Seccional da inscrição. Só advogado | não |
| `oab_kind` | ENUM | sim | — | `principal`, `suplementar` ou `transitoria`. Só advogado | não |

O `ON UPDATE` aparece só no DDL do MySQL, escrito na migration. O SQLite dos testes não tem esse recurso, e por isso o model também usa `onupdate=utcnow`.

O CHECK `ck_users_active_requires_verified` (`status <> 'active' OR email_verified_at IS NOT NULL`) impede uma conta ativa sem e-mail verificado, mesmo que a aplicação erre. A migration `0002` só o cria no MySQL, então o SQLite dos testes não o aplica.

Tipo, CPF e OAB (#60, migration `0006`):

- **`ck_users_oab_matches_type`**: a OAB vem completa (número, UF e tipo) se e somente se `user_type = 'lawyer'`. A regra também vive no domínio (`domain/oab.py`), que dá a mensagem em PT-BR; o CHECK pega um erro da aplicação ou um INSERT manual (erro 3819). O model declara o CHECK, então o SQLite dos testes também o aplica.
- **`uq_users_oab_uf_oab_number`** (0006 a 0008): a mesma inscrição não servia a duas contas. A `0009` (#64, D-U6) o retira: o número que outra conta já informou vira reivindicação pendente em `oab_registrations` (§5.13), e some o `409 oab_already_registered`.
- **Duplicidade**: o cadastro faz só o INSERT, e o adapter traduz a constraint violada em erro de domínio por campo (`uq_users_email`, `uq_users_cpf_hmac` → `409` com `email_already_registered` ou `cpf_already_registered`). O nome vem da mensagem do erro 1062 no MySQL e das colunas no SQLite. O mapeamento fica num dicionário só (`_DUPLICATE_ERRORS` em `adapters/repositories.py`), que a #61 troca pela resposta uniforme.
- **Usuários antigos**: a `0006` conta as linhas de `users` antes do `ALTER` e falha com "N usuário(s) sem CPF em users; rode `make reset`…" se houver alguma. Não há ambiente implantado (#17), e um `ADD COLUMN NOT NULL` sem essa checagem gravaria `''` no `cpf_hmac` e quebraria o UNIQUE a partir da 2ª linha. Uma coluna nula com CHECK provisório deixaria um estado temporário no modelo definitivo.
- **Inscrições da OAB**: desde o #64 o código lê de `oab_registrations` (§5.13). As colunas `users.oab_*` continuam com **escrita dupla** da principal (cadastro e transferência) até o *contract* (D-U7), porque o `ck_users_oab_matches_type` ainda exige a OAB de todo `lawyer`. Na entrada, `users.oab_kind` é sempre `principal`; `transitoria` fica no ENUM só pelas linhas antigas.

### 5.2 `veriditi.email_verification_codes` (dono: auth)

```sql
CREATE TABLE email_verification_codes (
  id          BIGINT      NOT NULL AUTO_INCREMENT,
  user_id     BIGINT      NOT NULL,
  purpose     ENUM('email_verification','mfa') NOT NULL DEFAULT 'email_verification',
  code_hash   CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  attempts    TINYINT     NOT NULL DEFAULT 0,
  expires_at  DATETIME(6) NOT NULL,
  consumed_at DATETIME(6) NULL,
  created_at  DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_email_verification_codes PRIMARY KEY (id),
  CONSTRAINT fk_email_verification_codes_user_id_users FOREIGN KEY (user_id) REFERENCES users (id),
  CONSTRAINT ck_email_verification_codes_attempts_non_negative CHECK (attempts >= 0),
  INDEX ix_email_verification_codes_user_id_consumed_at (user_id, consumed_at)
);
```

| Coluna | Tipo | Nulo | Padrão | Descrição | PII |
|---|---|---|---|---|---|
| `user_id` | BIGINT | não | — | FK para `users`, com `RESTRICT`: usuário nunca é apagado | não |
| `purpose` | ENUM | não | `email_verification` | `mfa` é o fallback por e-mail do #18 | não |
| `code_hash` | CHAR(64) ascii | não | — | HMAC-SHA256 do código com `VERIFICATION_PEPPER` (#8). Com SHA-256 puro, 10⁶ códigos cairiam por força bruta se a tabela vazasse | não |
| `attempts` | TINYINT | não | 0 | Tentativas erradas; na 5ª o código é invalidado (#8) | não |
| `expires_at` | DATETIME(6) | não | — | Criação + 15 min | não |
| `consumed_at` | DATETIME(6) | sim | — | Uso bem-sucedido **ou** invalidação (novo código, 5 erros) | não |

### 5.3 `veriditi.refresh_tokens` (dono: auth)

```sql
CREATE TABLE refresh_tokens (
  id            BIGINT      NOT NULL AUTO_INCREMENT,
  user_id       BIGINT      NOT NULL,
  tenant_id     BIGINT      NOT NULL,   -- 0010 (NULL) e 0012 (NOT NULL), §5.14
  token_hash    CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  family_id     CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  expires_at    DATETIME(6) NOT NULL,
  revoked_at    DATETIME(6) NULL,
  revoke_reason ENUM('rotated','logout','reuse_detected','password_reset','membership_removed') NULL,
  created_ip    VARCHAR(45) NULL,
  user_agent    VARCHAR(255) NULL,
  created_at    DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_refresh_tokens PRIMARY KEY (id),
  CONSTRAINT uq_refresh_tokens_token_hash UNIQUE (token_hash),
  CONSTRAINT fk_refresh_tokens_user_id_users FOREIGN KEY (user_id) REFERENCES users (id),
  CONSTRAINT fk_refresh_tokens_tenant_id_tenants FOREIGN KEY (tenant_id) REFERENCES tenants (id),  -- 0010 (#103)
  CONSTRAINT ck_refresh_tokens_revocation_consistent CHECK ((revoked_at IS NULL) = (revoke_reason IS NULL)),
  INDEX ix_refresh_tokens_user_id_revoked_at (user_id, revoked_at),
  INDEX ix_refresh_tokens_tenant_id_user_id (tenant_id, user_id)  -- 0010 (#103)
);
```

| Coluna | Tipo | Nulo | Padrão | Descrição | PII |
|---|---|---|---|---|---|
| `tenant_id` | BIGINT | não | — | Tenant ativo da sessão (FK para `tenants`): o login grava o pessoal, o `POST /auth/context` o troca no token vivo e a rotação o preserva (#105) | não |
| `token_hash` | CHAR(64) ascii | não | — | SHA-256 do token opaco de 32 bytes (#9). O token em si nunca é gravado | não |
| `family_id` | CHAR(36) ascii | não | — | UUID da cadeia de rotação, criado no login | não |
| `expires_at` | DATETIME(6) | não | — | Criação + 7 dias | não |
| `revoked_at` / `revoke_reason` | DATETIME(6) / ENUM | sim | — | Preenchidos juntos (CHECK). `reuse_detected` alimenta a auditoria `auth.session.refresh_reuse_detected`. `password_reset` (migration `0005`, #19) marca as sessões encerradas pela redefinição de senha; o refresh revogado assim dá 401 sem disparar a detecção de reuso. `membership_removed` (migration `0011`, #104) marca as sessões do tenant de quem foi removido ou saiu da organização, também com 401 sem detecção de reuso. Só `rotated` e `reuse_detected` contam como reuso, inclusive quando a revogação acontece durante o refresh (#105) | não |
| `created_ip` | VARCHAR(45) | sim | — | IPv4 ou IPv6 textual | **sim** |
| `user_agent` | VARCHAR(255) | sim | — | Navegador da sessão | **sim** |

### 5.4 `veriditi.notifications_sent` (dono: notification)

```sql
CREATE TABLE notifications_sent (
  id              BIGINT       NOT NULL AUTO_INCREMENT,
  idempotency_key VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  template        VARCHAR(64)  NOT NULL,
  status          ENUM('pending','sent','failed') NOT NULL DEFAULT 'pending',
  attempts        TINYINT      NOT NULL DEFAULT 0,
  message_id      VARCHAR(255) NULL,
  created_at      DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  sent_at         DATETIME(6)  NULL,
  CONSTRAINT pk_notifications_sent PRIMARY KEY (id),
  CONSTRAINT uq_notifications_sent_idempotency_key UNIQUE (idempotency_key),
  CONSTRAINT ck_notifications_sent_attempts_non_negative CHECK (attempts >= 0),
  CONSTRAINT ck_notifications_sent_sent_requires_sent_at CHECK (status <> 'sent' OR sent_at IS NOT NULL)
);
```

| Coluna | Tipo | Nulo | Padrão | Descrição | PII |
|---|---|---|---|---|---|
| `idempotency_key` | VARCHAR(128) ascii | não | — | Gerada pelo produtor (ex.: `email_verification:<code_id>`) | não |
| `template` | VARCHAR(64) | não | — | Ex.: `email_verification`, `welcome` | não |
| `status` | ENUM | não | `pending` | `pending` na reserva; `sent` ou `failed` só pelo UPDATE condicional do fim do envio (`failed` depois das 3 tentativas ou de um erro 5xx) | não |
| `attempts` | TINYINT | não | 0 | Tentativas de envio SMTP, gravadas só no fim: 0 enquanto `pending` | não |
| `message_id` | VARCHAR(255) | sim | — | `Message-ID` (com `<>`) gerado pelo notification no domínio do `SMTP_FROM`, igual em todas as tentativas. Gravado só em `sent`; em `failed` fica NULL | não |
| `sent_at` | DATETIME(6) | sim | — | Obrigatório quando `status = 'sent'` | não |

O destinatário **não** é gravado: deduplicar não precisa dele, e a auditoria já registra o e-mail mascarado (#6).

**Ciclo de vida (#6).** O `POST /internal/notifications` valida o `data`, renderiza o e-mail e só então reserva a chave com um `INSERT` (`pending`, `attempts = 0`), sem SELECT antes. O `202` sai depois do COMMIT, e o envio roda depois da resposta. No fim, um `UPDATE … SET status, attempts, message_id, sent_at WHERE id = :id AND status = 'pending'` grava `sent` ou `failed`; uma linha terminada nunca regride.

| Situação no POST | Ação | E-mail | Auditoria |
|---|---|---|---|
| Chave nova | `INSERT` `pending`, COMMIT, agenda o envio | sim, depois da resposta | `notification.email.sent` ou `.failed` no fim |
| Chave existente `pending` | 1062 → `SELECT status` só para o log `notification_duplicate` | não (em andamento ou órfã) | não |
| Chave existente `sent` | idem | não | não |
| Chave existente `failed` | idem: **terminal para a mesma chave** | não | não |

O `failed` não reenvia pela mesma chave porque a deduplicação é permanente (§14), e o reenvio do código no auth (#8/#13) gera um código novo, com chave nova. Com a entrega da #37 (migration `notification 0002`, [ADR-031](adr/0031-outbox-e-redis-streams.md)), os produtores gravam pedidos em `<serviço>_outbox` e o consumidor do stream `events.notifications` executa a entrega antes de dar `XACK` (sobrevivendo à queda do notification ou do Redis antes do consumo); ainda assim, uma falha permanente de SMTP continua exigindo chave nova. O `notification` também possui `notification_outbox` para seus próprios eventos de auditoria (`notification.email.sent`/`.failed`).

**`pending` órfão.** Se o processo morrer entre o COMMIT da reserva e o fim do envio (SIGKILL, OOM, deploy), a linha fica `pending` para sempre e a chave fica bloqueada. Não há como retomar: destinatário e `data` não são gravados, por desenho. Mitigações: `stop_grace_period: 65s` no compose (o uvicorn espera o envio terminar), o reenvio do código no auth, o consumo síncrono no stream `events.notifications` (que só dá `XACK` após tentar o SMTP) e esta consulta de detecção (sem índice: a tabela é pequena; a limpeza do #35 não foi implementada nesta entrega):

```sql
SELECT id, idempotency_key, template, created_at
FROM notifications_sent
WHERE status = 'pending' AND created_at < UTC_TIMESTAMP(6) - INTERVAL 10 MINUTE;
```

O `stop_grace_period` cobre o pior caso de um envio, com `SMTP_TIMEOUT_SECONDS = 10` (T). Envios simultâneos correm em paralelo, então o pior caso não soma entre eles:

| Etapa | Teto | Entrega na 3ª tentativa | 3 tentativas falhas |
|---|---|---|---|
| Tentativa que falha (conexão, TLS, AUTH e envio, num `asyncio.timeout` só) | T | 2 × 10 s | 3 × 10 s |
| Esperas entre tentativas | 1 s + 2 s | 3 s | 3 s |
| Tentativa que entrega | T | 10 s | — |
| `QUIT` depois da entrega, fora do timeout da tentativa e sem mudar o resultado | T | 10 s | — |
| `UPDATE` final (conexão do pool e lock incluídos); estourado, vira `notification_status_update_failed` e a linha fica `pending` | 5 s | 5 s | 5 s |
| Auditoria: gravação na `notification_outbox` (#37) ou, com `EVENTS_TRANSPORT=http`, `timeout=2.0` do httpx por fase (pool, conexão, escrita e leitura) | até 4 × 2 s | 8 s | 8 s |
| **Total** | 4T + 16 s | **56 s** | **46 s** |

Os 65 s deixam 9 s para o resto do shutdown. Com `SMTP_TIMEOUT_SECONDS` maior que 10, suba o `stop_grace_period` para pelo menos 4T + 16 s mais a folga.

### 5.5 `veriditi_logs.audit_events` (dono: monitoring)

```sql
CREATE TABLE audit_events (
  id            BIGINT      NOT NULL AUTO_INCREMENT,
  event_id      CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  occurred_at   DATETIME(6) NOT NULL,
  received_at   DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  service       VARCHAR(40) NOT NULL,
  action        VARCHAR(80) NOT NULL,
  outcome       ENUM('success','failure') NOT NULL,
  actor_id      BIGINT      NULL,
  actor_ip      VARCHAR(45) NULL,
  request_id    CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL,
  resource_type VARCHAR(40) NULL,
  resource_id   VARCHAR(64) NULL,
  metadata      JSON        NULL,
  prev_hash     CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  hash          CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  tenant_id     BIGINT      NULL,   -- 0003 (#110): última coluna, ADD COLUMN ... ALGORITHM=INSTANT
  CONSTRAINT pk_audit_events PRIMARY KEY (id),
  CONSTRAINT uq_audit_events_event_id UNIQUE (event_id),
  CONSTRAINT uq_audit_events_hash UNIQUE (hash),
  INDEX ix_audit_events_actor_id_occurred_at (actor_id, occurred_at),
  INDEX ix_audit_events_action_occurred_at (action, occurred_at),
  INDEX ix_audit_events_actor_id_id (actor_id, id),
  INDEX ix_audit_events_resource_type_resource_id (resource_type, resource_id),
  INDEX ix_audit_events_tenant_id_occurred_at (tenant_id, occurred_at),   -- 0003 (#110)
  INDEX ix_audit_events_tenant_id_id (tenant_id, id)                       -- 0003 (#110)
);

-- Cabeça da cadeia (#34): uma linha só, criada pela migration 0002
CREATE TABLE audit_chain_head (
  id            SMALLINT    NOT NULL,
  last_event_id BIGINT      NOT NULL,
  last_hash     CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  updated_at    DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_audit_chain_head PRIMARY KEY (id),
  CONSTRAINT ck_audit_chain_head_single_row CHECK (id = 1)
);
```

| Coluna | Tipo | Nulo | Padrão | Descrição | PII |
|---|---|---|---|---|---|
| `event_id` | CHAR(36) ascii | não | — | UUID gerado pelo produtor; deduplica reenvios. A primeira escrita vence; um reenvio com conteúdo diferente gera o warning `audit_event_conflict` com os nomes dos campos divergentes, sem valores | não |
| `occurred_at` | DATETIME(6) | não | — | Relógio do produtor | não |
| `received_at` | DATETIME(6) | não | agora (UTC) | Relógio confiável do monitoring (#5), gravado explicitamente pelo caso de uso. O DEFAULT é a defesa para INSERT manual | não |
| `service` / `action` | VARCHAR | não | — | `action` segue `<serviço>.<entidade>.<verbo_passado>` (#4) | não |
| `actor_id` | BIGINT | sim | — | `veriditi.users.id` lógico; `NULL` = anônimo ou sistema | não |
| `actor_ip` | VARCHAR(45) | sim | — | IP de origem | **sim** |
| `request_id` | CHAR(36) ascii | sim | — | Correlação com os logs da aplicação (`X-Request-ID`) | não |
| `tenant_id` | BIGINT | sim | — | Em qual tenant a ação ocorreu (`tenants.id` lógico, sem FK: ADR-015); `NULL` = sem tenant (migration `0003`, #110). O `AuditEvent` da lib o herda do tenant ativo da requisição (`get_current_user`); o produtor que age sobre outro tenant o passa explícito. Nunca vem do corpo de uma rota de leitura | não |
| `metadata` | JSON | sim | — | Nunca guarda senha, token ou código: o valor de toda chave sensível, em qualquer nível, vira `[redacted]` pelo `veriditi_common.logging.redact` (a mesma regra `is_sensitive_key` dos logs) e a chave fica. `{}` é gravado como NULL e NULL volta como `{}` na API. No model, o atributo Python se chama `metadata_`, porque `metadata` é reservado no SQLAlchemy declarativo | depende |

**Cadeia de hash (#34, migration `0002`).** `hash = SHA-256(prev_hash || JSON canônico)`, com o primeiro evento encadeado em 64 zeros. O JSON canônico (`monitoring_service/chain.py`) tem todas as colunas menos o `id`, chaves ordenadas, datas em UTC com microssegundos, `{}` igual a NULL e números com ponto flutuante em 15 dígitos significativos (o JSON do MySQL devolve o double com 16, e a cadeia sã não pode quebrar por arredondamento).

- **`tenant_id` no hash (#110).** O JSON canônico inclui `tenant_id` **só quando não é nulo**: com tenant nulo a chave é omitida. Assim os eventos gravados antes da `0003` (e os sem tenant) mantêm o mesmo JSON e o mesmo hash, e continuam verificando sem reencadear; já pôr, tirar ou trocar o tenant de um evento muda o JSON e quebra o hash dele, apontado pelo `verify-chain` no `id` certo (testes em SQLite e no MySQL, `test_root_tampering_breaks_the_verification`). Gravar `"tenant_id": null` mudaria o hash de toda a trilha antiga.
- **Trilha do tenant (#110).** `GET /audit/tenant` (pelo gateway, `GET /api/audit/tenant`) exige `members:manage` (só `admin`; `member` recebe 403) e lista os eventos do tenant do contexto injetado pelo gateway, mais recentes primeiro, com cursor por `id` (`ix_audit_events_tenant_id_id`) e `actor_id` em cada item, sem `metadata`, e-mail nem nome. Um `tenant_id` na query é ignorado (IDOR). `GET /internal/events` ganha o filtro `tenant_id`. `GET /audit/me` não mudou: eventos do usuário em qualquer tenant.
- **Inserção serializada**: na mesma transação, `SELECT … FROM audit_chain_head WHERE id = 1 FOR UPDATE`, `INSERT` com `prev_hash = last_hash` e `UPDATE audit_chain_head SET last_event_id, last_hash`. Travar o último evento não bastaria: duas transações esperando a mesma linha encadeariam no mesmo hash. Teste com 20 eventos simultâneos em `services/monitoring/tests/mysql/test_hash_chain_mysql.py`.
- **Verificação**: percorre por `id` em lotes de 500. `prev_hash` diferente do hash anterior aponta evento alterado ou apagado antes dele; hash recalculado diferente aponta o próprio evento alterado; a cabeça diferente do último evento aponta o fim cortado. Os três casos são provados com o `root` do MySQL.
- **Âncora**: o `make audit-anchor` publica o hash do último evento fora do banco (log e e-mail). Quem reescrever a trilha inteira recalculando os hashes ainda diverge das âncoras já enviadas.
- A migration `0002` encadeia os eventos que já existiam, na ordem do `id`, antes de tornar as colunas `NOT NULL`.

- Limites de entrada (#5): o `metadata` tem no máximo 16 KiB em JSON compacto (UTF-8) e 8 níveis de aninhamento, contando o próprio objeto; acima disso, 422. O corpo do `POST /internal/events` tem no máximo 64 KiB (`BodySizeLimitMiddleware` da lib, pelo `Content-Length` ou contando o stream), acima disso, `413 payload_too_large`. Um aninhamento acima do limite de recursão do `json.loads` (por volta de 10 mil níveis, o que cabe em 64 KiB) nem chega à validação: o FastAPI responde `400 http_error` ao ler o corpo. Por consequência, uma página do `GET` com `limit=200` fica em torno de 200 × 17 KiB ≈ 3,4 MB.
- O JSON do MySQL guarda número com casa decimal como double e o devolve com 16 dígitos significativos (`1794481488.1332421` volta `1794481488.133242`): o `metadata` não preserva os 17 dígitos que o Python escreve. Por isso a comparação do `audit_event_conflict` usa `math.isclose(rel_tol=1e-15)` para floats. Valores que precisam de precisão exata devem ir como string ou inteiro.
- As regras abaixo e os limites do `metadata` ficam no `AuditEvent` da lib, então o produtor nem consegue montar um evento que o monitoring recusaria; o `AuditEventIn` só tira os defaults. Viram 422 na entrada, não 500 no INSERT: `occurred_at` fora dos anos 1000 a 9999 depois da conversão para UTC (inclusive o estouro de `astimezone`, também no `from`/`to` do GET); `NaN` e `Infinity`; texto com surrogate solto (`\ud800`), em chaves e valores do `metadata` e em `resource_type`/`resource_id`. Também viram 422 os inteiros fora da faixa do BIGINT com sinal (−2⁶³ a 2⁶³−1). Esse limite não é uma recusa do MySQL: acima dele, o JSON guarda o número como uint64 ou o converte em double sem avisar, perdendo precisão; um número que não cabe nem em double, aí sim, é recusado.
- A redação do `metadata` é por **nome de chave**: um segredo no valor de uma chave neutra (`note: "Bearer …"`) passa. Não pôr segredo em valores é responsabilidade do produtor.
- Um INSERT duplicado consome um `id` (o InnoDB não devolve o `AUTO_INCREMENT`), então os ids não são contíguos.
- A ordem do `id` é a da reserva do `AUTO_INCREMENT`, não a dos COMMITs: uma transação lenta pode confirmar o `id` 6 depois que o 7 já está visível. O cursor `after_id` é estável para paginar dados já confirmados, mas **não serve para acompanhar a cauda** com escritas concorrentes: quem leu até o 7 nunca verá o 6. Por isso o encadeamento do #34 usa a cabeça travada em `audit_chain_head` (`FOR UPDATE`) em vez de `after_id`; qualquer leitura incremental futura precisaria de uma marca d'água atrasada (`received_at < now() - Δ`, com Δ maior que a transação mais longa) ou de uma sequência gerada sob lock na mesma transação do INSERT. `occurred_at` também não serve, porque depende do relógio do produtor.

### 5.6 `veriditi.password_reset_tokens` (dono: auth, Sprint 2)

Criada pela migration `0005` do auth (#19), que também acrescenta `password_reset` ao fim do ENUM `refresh_tokens.revoke_reason`. Acrescentar no fim é um `ALTER` instantâneo no InnoDB; o `downgrade` converte `password_reset` em `logout` antes de tirar o valor.

```sql
CREATE TABLE password_reset_tokens (
  id           BIGINT      NOT NULL AUTO_INCREMENT,
  user_id      BIGINT      NOT NULL,
  token_hash   CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  expires_at   DATETIME(6) NOT NULL,
  consumed_at  DATETIME(6) NULL,
  requested_ip VARCHAR(45) NULL,
  created_at   DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_password_reset_tokens PRIMARY KEY (id),
  CONSTRAINT uq_password_reset_tokens_token_hash UNIQUE (token_hash),
  CONSTRAINT fk_password_reset_tokens_user_id_users FOREIGN KEY (user_id) REFERENCES users (id),
  INDEX ix_password_reset_tokens_user_id_consumed_at (user_id, consumed_at)
);
```

| Coluna | Tipo | Nulo | Padrão | Descrição | PII |
|---|---|---|---|---|---|
| `user_id` | BIGINT | não | — | FK para `users`, com `RESTRICT` | não |
| `token_hash` | CHAR(64) ascii | não | — | SHA-256 puro do token `secrets.token_urlsafe(32)` (#19). O token tem 256 bits, então dispensa o pepper que o código de 6 dígitos precisa (§5.2). O token em si só existe no e-mail | não |
| `expires_at` | DATETIME(6) | não | — | Criação + 30 min (`PASSWORD_RESET_TTL_MINUTES`) | não |
| `consumed_at` | DATETIME(6) | sim | — | Uso bem-sucedido **ou** substituição por um pedido novo, como em `email_verification_codes` | não |
| `requested_ip` | VARCHAR(45) | sim | — | IP de quem pediu o link, para investigar abuso | **sim** |

Só conta `active` recebe token: pedido para conta inexistente, `pending_verification` ou `blocked` não grava nada (#19, anti-enumeração). Token malformado, inexistente, expirado, usado ou substituído dá sempre o mesmo `400 invalid_reset_token`.

### 5.7 `veriditi.credit_packages` (dono: payment, REQ05)

Criada pela migration `0001` do payment (#21), com o seed dos pacotes da **D2** do Documento de Requisitos. O Apêndice A pede nome, quantidade de créditos, valor por crédito e descrição dos benefícios. O `payment_svc` só tem `SELECT`: o catálogo muda por migration.

```sql
CREATE TABLE credit_packages (
  id               INT          NOT NULL AUTO_INCREMENT,
  code             VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  name             VARCHAR(60)  NOT NULL,
  credits          INT          NOT NULL,
  unit_price_cents INT          NOT NULL,
  price_cents      INT          NOT NULL,
  currency         CHAR(3) CHARACTER SET ascii COLLATE ascii_bin NOT NULL DEFAULT 'BRL',
  benefits         VARCHAR(500) NOT NULL,
  highlight        BOOL         NOT NULL DEFAULT 0,
  active           BOOL         NOT NULL DEFAULT 1,
  created_at       DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_credit_packages PRIMARY KEY (id),
  CONSTRAINT uq_credit_packages_code UNIQUE (code),
  CONSTRAINT ck_credit_packages_credits_positive CHECK (credits > 0),
  CONSTRAINT ck_credit_packages_unit_price_positive CHECK (unit_price_cents > 0),
  CONSTRAINT ck_credit_packages_price_matches_unit CHECK (price_cents = credits * unit_price_cents)
);
```

| `code` | Nome | Créditos | Valor por crédito | Preço | Destaque |
|---|---|---|---|---|---|
| `basico` | Básico | 5 | R$ 5,00 | R$ 25,00 | não |
| `medio` | Médio | 20 | R$ 4,00 | R$ 80,00 | sim |
| `premium` | Premium | 60 | R$ 3,50 | R$ 210,00 | não |

O Documento de Requisitos não fixa os valores. Os totais são os que a #21 já previa, agora com os nomes da D2. Valores sempre em centavos inteiros.

### 5.8 `veriditi.orders` (dono: payment, REQ05)

Criada pela migration `0002` do payment (#22), adaptada para `tenant_id` e particionamento nas `0004`/`0005` (#107, §5.15) e estendida com `payment_method` e `checkout_url` na `0007` (#115, [ADR-029](adr/0029-dois-caminhos-de-pagamento-req06.md)). O pedido copia do pacote os créditos e o valor (o cliente nunca os informa) e guarda os dados de faturamento do Apêndice A. **O CPF fica só mascarado**: o número completo vai apenas ao provedor de pagamento (ADR-013, ADR-024, ADR-025).

```sql
-- DDL base da 0002 + colunas da 0007 (#115); para PK (tenant_id, id), índices finais,
-- remoção da FK de credit_packages e PARTITION BY HASH(tenant_id) da 0004/0005 (#107), ver §5.15
CREATE TABLE orders (
  id                  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  user_id             BIGINT       NOT NULL,
  package_id          INT          NOT NULL,
  credits             INT          NOT NULL,
  amount_cents        INT          NOT NULL,
  status              ENUM('pending','paid','expired','failed') NOT NULL DEFAULT 'pending',
  provider            VARCHAR(30) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  provider_payment_id VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NULL,
  pix_copy_paste      TEXT         NULL,
  payment_method      VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL DEFAULT 'pix', -- 0007 (#115)
  checkout_url        VARCHAR(500) NULL,                                                      -- 0007 (#115)
  idempotency_key     VARCHAR(80) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  billing_name        VARCHAR(120) NOT NULL,
  billing_email       VARCHAR(255) NOT NULL,
  billing_phone       VARCHAR(11) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  billing_cpf_masked  CHAR(14) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  billing_cep         CHAR(8) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  billing_street      VARCHAR(120) NOT NULL,
  billing_number      VARCHAR(10)  NOT NULL,
  billing_complement  VARCHAR(60)  NULL,
  billing_district    VARCHAR(60)  NOT NULL,
  billing_city        VARCHAR(60)  NOT NULL,
  billing_state       CHAR(2) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  expires_at          DATETIME(6)  NOT NULL,
  paid_at             DATETIME(6)  NULL,
  created_at          DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at          DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_orders PRIMARY KEY (id),
  CONSTRAINT uq_orders_user_id_idempotency_key UNIQUE (user_id, idempotency_key),
  CONSTRAINT uq_orders_provider_payment_id UNIQUE (provider_payment_id),
  CONSTRAINT fk_orders_package_id_credit_packages FOREIGN KEY (package_id) REFERENCES credit_packages (id),
  CONSTRAINT ck_orders_credits_positive CHECK (credits > 0),
  CONSTRAINT ck_orders_amount_positive CHECK (amount_cents > 0),
  CONSTRAINT ck_orders_paid_requires_paid_at CHECK (status <> 'paid' OR paid_at IS NOT NULL),
  INDEX ix_orders_user_id_created_at (user_id, created_at),
  INDEX ix_orders_package_id (package_id)
);
```

| Coluna | Descrição | PII |
|---|---|---|
| `tenant_id` (`0004`, §5.15) | Dono do pedido (conta pessoal ou organização), parte da PK `(tenant_id, id)` e chave de partição | não |
| `user_id` | Referência lógica a `users.id` (quem comprou — só `admin`; sem FK entre serviços, §7) | não |
| `credits`, `amount_cents` | Snapshot do pacote na hora do pedido; mudar o catálogo não altera pedidos antigos | não |
| `status` | `pending` → `paid` (confirmação), `expired` (30 min, na leitura) ou `failed` (provedor fora do ar). Transições condicionais via `UPDATE … WHERE status = …` (o provedor também pode confirmar pedido `expired`/`failed` se o pagamento entrou) | não |
| `idempotency_key` | `Idempotency-Key` do `POST /api/orders`; repetir a chave devolve o mesmo pedido (mesmo `package_code` e mesmo `payment_method`; senão 409) | não |
| `pix_copy_paste` | Código PIX copia-e-cola (BR Code). O QR Code é gerado dele na hora e não é gravado | não |
| `payment_method` (`0007`) | `VARCHAR(20)` ascii_bin (`pix` padrão ou `mercadopago` no Checkout Pro, ADR-029). Entra na checagem de idempotência | não |
| `checkout_url` (`0007`) | `VARCHAR(500)` nula; URL da *preference* do Checkout Pro (`NULL` nos pedidos PIX) | não |
| `billing_*` | Dados da compra do Apêndice A | **sim** |
| `billing_cpf_masked` | `***.982.247-**`, o mesmo formato do `/me` | parcial |

### 5.9 `veriditi.credit_wallets`, `veriditi.credit_ledger` e `payment_webhook_events` (dono: payment, #73, #24, #23)

Migrations `0003` (#73) e `0006` (#23) do payment (com delta multi-tenant na `0004`/`0005`, #107, §5.15). A carteira guarda o saldo atual do tenant, que é o cache do `SUM(delta)` do ledger. O ledger é **append-only**: o `payment_svc` só tem `SELECT, INSERT` nele.

```sql
-- DDL base da 0003; na 0004/0005 (#107, §5.15), `credit_wallets.user_id` vira `tenant_id` (PK),
-- e `credit_ledger` recebe `tenant_id` (PK `(tenant_id, id)` + PARTITION BY HASH(tenant_id) PARTITIONS 8),
-- renomeia `user_id` para `actor_user_id` e perde a FK para `credit_wallets`.
CREATE TABLE credit_wallets (
  user_id    BIGINT      NOT NULL,
  balance    INT         NOT NULL DEFAULT 0,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_credit_wallets PRIMARY KEY (user_id),
  CONSTRAINT ck_credit_wallets_balance_not_negative CHECK (balance >= 0)
);

CREATE TABLE credit_ledger (
  id            BIGINT      NOT NULL AUTO_INCREMENT,
  user_id       BIGINT      NOT NULL,
  delta         INT         NOT NULL,
  reason        ENUM('purchase','capture','refund','adjustment') NOT NULL,
  reference_id  VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  balance_after INT         NOT NULL,
  created_at    DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_credit_ledger PRIMARY KEY (id),
  CONSTRAINT uq_credit_ledger_reason_reference_id UNIQUE (reason, reference_id),
  CONSTRAINT fk_credit_ledger_user_id_credit_wallets FOREIGN KEY (user_id) REFERENCES credit_wallets (user_id),
  CONSTRAINT ck_credit_ledger_delta_not_zero CHECK (delta <> 0),
  CONSTRAINT ck_credit_ledger_balance_after_not_negative CHECK (balance_after >= 0),
  INDEX ix_credit_ledger_user_id_id (user_id, id)
);
```

A confirmação do pagamento é uma transação só (já com o esquema por tenant da `0004`/`0005`, §5.15): `UPDATE orders SET status = 'paid' … WHERE tenant_id = :t AND id = :id AND status IN ('pending', …)`, `UPDATE credit_wallets SET balance = balance + :n WHERE tenant_id = :t` e o `INSERT` no ledger (`tenant_id`, `actor_user_id`, `reason = 'purchase'`, `reference_id` = id do pedido), além do staging em `payment_outbox` na mesma transação (`0008`, #37). A transição condicional e o `UNIQUE (tenant_id, reason, reference_id)` garantem um crédito por pedido, mesmo com confirmações concorrentes (teste com MySQL real em `services/payment/tests/mysql/test_payment_mysql.py`). O débito da captura (#24) é o espelho: `UPDATE credit_wallets SET balance = balance - :n WHERE tenant_id = :t AND balance >= :n` e o `INSERT` com `reason = 'capture'` e `reference_id` = id da captura. O `UPDATE` condicional é atômico no InnoDB: dois débitos simultâneos nunca deixam o saldo negativo, sem `SELECT … FOR UPDATE`, e 0 linhas afetadas é saldo insuficiente. O estorno (`reason = 'refund'`) usa o mesmo `reference_id` do débito e devolve exatamente o valor dele; o `UNIQUE (tenant_id, reason, reference_id)` garante um débito e um estorno por captura. O saldo da carteira é só um cache do `SUM(delta)` do ledger, e os testes com MySQL conferem os dois.

**Fila durável de webhooks (`payment_webhook_events`, migration `0006`, #23):**

```sql
CREATE TABLE payment_webhook_events (
  id                  BIGINT      NOT NULL AUTO_INCREMENT,
  provider            VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  provider_payment_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  received_at         DATETIME(6) NOT NULL,
  processed_at        DATETIME(6) NULL,
  attempts            INT         NOT NULL DEFAULT 0,
  last_error          VARCHAR(200) NULL,
  CONSTRAINT pk_payment_webhook_events PRIMARY KEY (id),
  CONSTRAINT uq_payment_webhook_events_provider_provider_payment_id UNIQUE (provider, provider_payment_id),
  INDEX ix_payment_webhook_events_processed_at_id (processed_at, id)
);
```

A gravação é um upsert (`ON DUPLICATE KEY UPDATE`) que **reabre** a linha (`processed_at = NULL`, `received_at` novo, `attempts = 0`) quando chega outro aviso do mesmo pagamento; o reconciliador consulta pendências por `ix_payment_webhook_events_processed_at_id` (`WHERE processed_at IS NULL AND received_at < :before AND attempts < :max`) e trava com `FOR UPDATE SKIP LOCKED`, mantendo a idempotência do crédito no ledger. **Sem `tenant_id` e sem partição:** a linha não tem dado de cliente, só o id do pagamento no provedor e o estado da fila. O `payment_svc` tem `SELECT, INSERT, UPDATE` (sem `DELETE`: a limpeza de linhas antigas é do operador).

### 5.10 `veriditi.evidences` e `veriditi.evidence_files` (dono: storage, #27)

Migrations `0001` (#27), `0002` (#28), `0003` (#109, §5.15) e `0005` (#156, [ADR-032](adr/0032-captura-interativa.md)) do storage. Uma prova por captura; cada arquivo dela, inclusive o `manifest.json`, é uma linha em `evidence_files` com a chave, a versão e o hash do objeto no bucket `evidences` (§8). O `storage_svc` só tem `SELECT, INSERT` nas duas: prova nunca muda nem sai do banco.

```sql
-- DDL base da 0001 + colunas da 0002 (#28) e 0005 (#156); para tenant_id, created_by_user_id,
-- PK (tenant_id, id), remoção da FK em evidence_files e PARTITION BY da 0003 (#109), ver §5.15
CREATE TABLE evidences (
  id              CHAR(36)    CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  capture_id      CHAR(36)    CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  user_id         BIGINT      NOT NULL,
  manifest_sha256 CHAR(64)    CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  retention_until DATETIME(6) NOT NULL,
  created_at      DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  -- Migration 0002 (#28): da captura, também no manifest, para listar sem abrir o bucket
  title           VARCHAR(200)  NULL,
  -- Migration 0005 (#156, ADR-032): distingue captura automática (worker) de aba interativa
  capture_source  ENUM('automatic','interactive') NOT NULL DEFAULT 'automatic',
  url             VARCHAR(2048) NOT NULL,
  started_at      DATETIME(6)   NOT NULL,
  finished_at     DATETIME(6)   NOT NULL,
  CONSTRAINT pk_evidences PRIMARY KEY (id),
  CONSTRAINT uq_evidences_capture_id UNIQUE (capture_id),
  INDEX ix_evidences_user_id_created_at_id (user_id, created_at, id)
);

CREATE TABLE evidence_files (
  id           BIGINT       NOT NULL AUTO_INCREMENT,
  evidence_id  CHAR(36)     CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  kind         ENUM('screenshot','video','html','manifest') NOT NULL,
  object_key   VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  version_id   VARCHAR(128) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  sha256       CHAR(64)     CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  size_bytes   BIGINT       NOT NULL,
  content_type VARCHAR(100) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_evidence_files PRIMARY KEY (id),
  CONSTRAINT uq_evidence_files_evidence_id_kind UNIQUE (evidence_id, kind),
  CONSTRAINT uq_evidence_files_object_key UNIQUE (object_key),
  CONSTRAINT fk_evidence_files_evidence_id_evidences FOREIGN KEY (evidence_id) REFERENCES evidences (id),
  CONSTRAINT ck_evidence_files_size_positive CHECK (size_bytes > 0),
  INDEX ix_evidence_files_sha256 (sha256)
);
```

- `capture_id`, `tenant_id` e `created_by_user_id` são referências lógicas (`captures` é do capture, `tenants` e `users` são do auth). O `UNIQUE (tenant_id, capture_id)` (desde a `0003`, antes `UNIQUE (capture_id)`) resolve a corrida de dois envios da mesma captura: o segundo recebe 409 `evidence_exists`.
- `capture_source` (`0005`, #156, [ADR-032](adr/0032-captura-interativa.md)): `ENUM('automatic','interactive') NOT NULL DEFAULT 'automatic'`. Identifica se a prova veio do worker automatizado (`automatic`, padrão das capturas existentes) ou do compartilhamento de aba pelo navegador (`interactive`, em que `details.capture_source = "interactive"` também entra no `manifest.json`).
- `manifest_sha256` é o **hash da prova**: SHA-256 do `manifest.json` serializado de forma canônica (`json.dumps(sort_keys=True, separators=(",", ":"))`). O manifest também é linha de `evidence_files` com o mesmo hash, então o `ix_evidence_files_sha256` acha a prova tanto pelo hash de um arquivo quanto pelo hash da prova (verificação pública, #28).
- `retention_until` é a menor data de Object Lock entre os arquivos, lida do `HEAD` de cada versão gravada. O `storage-svc` não define retenção (a policy nega `PutObjectRetention`): vale a retenção padrão do bucket.
- Com o Object Lock, objeto concluído não sai do bucket. Por isso os arquivos sobem por *multipart upload* e só são concluídos depois que todos chegaram com o hash conferido: um `X-Content-SHA256` divergente aborta os envios e nada fica gravado (422 `hash_mismatch`). Se o `INSERT` falhar depois do envio concluído, as versões ficam órfãs no bucket até o fim da retenção; o log registra a captura.

### 5.11 `veriditi.user_mfa`, `mfa_recovery_codes` e `mfa_challenges` (dono: auth, #18)

Migration `0007` do auth. O `auth_svc` tem `SELECT, INSERT, UPDATE` nas três, sem `DELETE`: o MFA não é desligado nesta entrega e códigos usados e desafios ficam como histórico.

```sql
CREATE TABLE user_mfa (
  user_id         BIGINT         NOT NULL,
  totp_secret_enc VARBINARY(255) NOT NULL,
  totp_last_step  BIGINT         NULL,
  enabled_at      DATETIME(6)    NULL,
  created_at      DATETIME(6)    NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at      DATETIME(6)    NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_user_mfa PRIMARY KEY (user_id),
  CONSTRAINT fk_user_mfa_user_id_users FOREIGN KEY (user_id) REFERENCES users (id)
);

CREATE TABLE mfa_recovery_codes (
  id         BIGINT      NOT NULL AUTO_INCREMENT,
  user_id    BIGINT      NOT NULL,
  code_hash  CHAR(64)    CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  used_at    DATETIME(6) NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_mfa_recovery_codes PRIMARY KEY (id),
  CONSTRAINT uq_mfa_recovery_codes_user_id_code_hash UNIQUE (user_id, code_hash),
  CONSTRAINT fk_mfa_recovery_codes_user_id_users FOREIGN KEY (user_id) REFERENCES users (id)
);

CREATE TABLE mfa_challenges (
  id              CHAR(36)    CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  user_id         BIGINT      NOT NULL,
  purpose         ENUM('setup','verify') NOT NULL,
  failed_attempts TINYINT     NOT NULL DEFAULT 0,
  expires_at      DATETIME(6) NOT NULL,
  consumed_at     DATETIME(6) NULL,
  created_ip      VARCHAR(45) NULL,
  created_at      DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_mfa_challenges PRIMARY KEY (id),
  CONSTRAINT fk_mfa_challenges_user_id_users FOREIGN KEY (user_id) REFERENCES users (id),
  CONSTRAINT ck_mfa_challenges_failed_attempts_non_negative CHECK (failed_attempts >= 0),
  INDEX ix_mfa_challenges_user_id (user_id)
);
```

- `user_mfa.totp_secret_enc` é um token Fernet (`MFA_ENCRYPTION_KEY`). A linha nasce no `totp/setup` com `enabled_at` nulo; repetir o setup troca o segredo só enquanto não ativado (`UPDATE … WHERE enabled_at IS NULL`). O `totp/confirm` ativa com `UPDATE … SET enabled_at = :now, totp_last_step = :passo WHERE user_id = :u AND enabled_at IS NULL` e grava os 10 códigos de recuperação na mesma transação.
- **Anti-replay do TOTP**: `UPDATE user_mfa SET totp_last_step = :passo WHERE user_id = :u AND enabled_at IS NOT NULL AND (totp_last_step IS NULL OR totp_last_step < :passo)`. Zero linhas é código repetido ou de passo anterior, também com duas requisições simultâneas.
- **Recuperação**: só o HMAC-SHA256 (`VERIFICATION_PEPPER`) do código normalizado. O uso é `UPDATE … SET used_at = :now WHERE user_id = :u AND code_hash = :h AND used_at IS NULL`.
- **`mfa_challenges`** guarda o estado do `mfa_token`: o JWT leva o `id` no `jti` e não pode ser revogado sozinho. Cada código errado faz `UPDATE … SET consumed_at = CASE WHEN failed_attempts + 1 >= 5 THEN :now ELSE consumed_at END, failed_attempts = failed_attempts + 1 WHERE id = :id AND consumed_at IS NULL`. O `consumed_at` vem antes no `SET` porque o MySQL avalia as atribuições da esquerda para a direita (teste com MySQL real em `services/auth/tests/mysql/test_mfa_mysql.py`). O sucesso consome o desafio com `WHERE consumed_at IS NULL AND expires_at > :now`: só uma requisição leva a sessão.
- O código de MFA por e-mail reaproveita `email_verification_codes` com `purpose = 'mfa'` (§5.2), com o mesmo cooldown e limite por hora do reenvio da verificação.

### 5.12 `veriditi.captures` (dono: capture, #29)

Migrations `0001` (#29), `0002` (#30), `0003` (#31) e `0004` (#109, §5.15) do capture. O `capture_svc` tem `SELECT, INSERT, UPDATE`, sem `DELETE`: a captura muda de status e fica como histórico do débito e do estorno.

```sql
-- DDL base da 0001 + colunas da 0002 (#30) e 0003 (#31); na 0004 (#109, §5.15), `user_id` é
-- renomeada para `created_by_user_id`, entra `tenant_id` NOT NULL e a tabela é particionada
CREATE TABLE captures (
  id              CHAR(36)      CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  user_id         BIGINT        NOT NULL,
  type            ENUM('screenshot','video') NOT NULL,
  device          ENUM('desktop','mobile') NOT NULL DEFAULT 'desktop',  -- migration 0002 (#30)
  duration_seconds TINYINT      NULL,                                    -- migration 0003 (#31)
  title           VARCHAR(120)  NOT NULL,
  url             VARCHAR(2048) NOT NULL,
  notes           VARCHAR(500)  NULL,
  status          ENUM('queued','processing','storing','completed','failed') NOT NULL DEFAULT 'queued',
  credits_charged INT           NOT NULL,
  evidence_id     CHAR(36)      CHARACTER SET ascii COLLATE ascii_bin NULL,
  manifest_sha256 CHAR(64)      CHARACTER SET ascii COLLATE ascii_bin NULL,
  error_code      VARCHAR(40)   CHARACTER SET ascii COLLATE ascii_bin NULL,
  attempts        TINYINT       NOT NULL DEFAULT 0,
  idempotency_key VARCHAR(80)   CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  requested_at    DATETIME(6)   NOT NULL,
  started_at      DATETIME(6)   NULL,
  finished_at     DATETIME(6)   NULL,
  updated_at      DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_captures PRIMARY KEY (id),
  CONSTRAINT uq_captures_user_id_idempotency_key UNIQUE (user_id, idempotency_key),
  CONSTRAINT ck_captures_credits_positive CHECK (credits_charged > 0),
  CONSTRAINT ck_captures_completed_has_evidence CHECK (status <> 'completed' OR evidence_id IS NOT NULL),
  CONSTRAINT ck_captures_duration_matches_type CHECK (
    (type = 'video' AND duration_seconds BETWEEN 10 AND 60) OR (type <> 'video' AND duration_seconds IS NULL)),
  INDEX ix_captures_user_id_requested_at_id (user_id, requested_at, id)
);
```

- `tenant_id`, `created_by_user_id` e `evidence_id` são referências lógicas (`tenants` e `users` são do auth, `evidences` é do storage).
- **Itens lógicos não implementados:** o snapshot `author_oab_*` (previsto no modelo lógico) ficou **fora da #109** e não existe no model nem nas migrations de `captures`; a tabela `CAPTURE_PRICES` também não existe. O custo é lido da configuração (`CAPTURE_PRICE_SCREENSHOT` e `CAPTURE_PRICE_VIDEO`, 1 e 3 por padrão) e gravado em `credits_charged` para o estorno devolver o valor da época.
- **Captura interativa (#156, [ADR-032](adr/0032-captura-interativa.md)):** `POST /captures/interactive` gera um `capture_id` determinístico (UUIDv5 por tenant, autor, `Idempotency-Key`, SHA-256 da mídia e metadados), debita a carteira do tenant no `payment` e envia a mídia diretamente ao `storage` (`capture_source = 'interactive'`), **sem gravar linha em `captures`**.
- **Saga do pedido (capturas automáticas):** débito no payment (`tenant_id`, `actor_user_id`, `reference_id` = id da captura), `INSERT` com `status = 'queued'` e o job na fila `capture:jobs` do Redis. Se o `INSERT` ou a fila falharem depois do débito, o débito é estornado; a fila fora do ar deixa a captura `failed` com `error_code = 'queue_unavailable'`.
- **Transições** sempre condicionais: `UPDATE captures SET status = :novo … WHERE tenant_id = :t AND id = :id AND status IN (:atuais)`. O job é idempotente: uma captura `completed` ou `failed` é ignorada se o job voltar, e dois workers terminando juntos mudam o status uma vez só. `started_at = COALESCE(started_at, :agora)` guarda o início da 1ª tentativa; `attempts` soma uma por tentativa.
- O e-mail do aviso (`capture_receipt`, `capture_failed`) vai só no job da fila, não na tabela.

### 5.13 `veriditi.oab_registrations` e `veriditi.oab_situation_periods` (dono: auth, #64)

Migrations `0008` e `0009` do auth. A `0008` é um **expand**: cria as tabelas e copia a OAB de `users` (cada advogado vira uma inscrição `pending` com um período `active` desde o cadastro, `source = 'manual'`, `inscribed_at` nulo). As colunas `users.oab_*`, o CHECK e o UNIQUE da §5.1 continuam até o código ler de `oab_registrations`; o *contract* que as remove é uma migration à parte.

```sql
CREATE TABLE oab_registrations (
  id                   BIGINT      NOT NULL AUTO_INCREMENT,
  user_id              BIGINT      NOT NULL,
  oab_uf               ENUM('AC','AL','AP','AM','BA','CE','DF','ES','GO','MA','MT','MS','MG','PA',
                            'PB','PR','PE','PI','RJ','RN','RS','RO','RR','SC','SP','SE','TO') NOT NULL,
  oab_number           VARCHAR(6) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  oab_kind             ENUM('principal','suplementar','transitoria','estagiario') NOT NULL,
  inscribed_at         DATE        NULL,
  situation            ENUM('active','inactive') NOT NULL DEFAULT 'active',
  ended_at             DATETIME(6) NULL,
  status               ENUM('pending','verified','rejected') NOT NULL DEFAULT 'pending',
  verified_at          DATETIME(6) NULL,
  active_of_user_id    BIGINT AS (CASE WHEN situation = 'active' AND status <> 'rejected'
                                       THEN user_id END) STORED,
  principal_of_user_id BIGINT AS (CASE WHEN oab_kind = 'principal' AND situation = 'active'
                                       AND status <> 'rejected' THEN user_id END) STORED,
  created_at           DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at           DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_oab_registrations PRIMARY KEY (id),
  CONSTRAINT uq_oab_registrations_oab_uf_oab_number_oab_kind UNIQUE (oab_uf, oab_number, oab_kind),
  CONSTRAINT uq_oab_registrations_active_of_user_id_oab_uf UNIQUE (active_of_user_id, oab_uf),
  CONSTRAINT uq_oab_registrations_principal_of_user_id UNIQUE (principal_of_user_id),
  CONSTRAINT fk_oab_registrations_user_id_users FOREIGN KEY (user_id) REFERENCES users (id),
  CONSTRAINT ck_oab_registrations_ended_matches_situation CHECK ((situation = 'active') = (ended_at IS NULL)),
  CONSTRAINT ck_oab_registrations_verified_requires_dates CHECK (
    status <> 'verified' OR (verified_at IS NOT NULL AND inscribed_at IS NOT NULL)),
  INDEX ix_oab_registrations_user_id (user_id)
);

CREATE TABLE oab_situation_periods (
  id                      BIGINT      NOT NULL AUTO_INCREMENT,
  oab_registration_id     BIGINT      NOT NULL,
  situation               ENUM('active','suspended','licensed','cancelled') NOT NULL,
  valid_from              DATETIME(6) NOT NULL,
  valid_to                DATETIME(6) NULL,
  recorded_at             DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  source                  ENUM('cna','manual') NOT NULL,
  open_of_registration_id BIGINT AS (CASE WHEN valid_to IS NULL THEN oab_registration_id END) STORED,
  CONSTRAINT pk_oab_situation_periods PRIMARY KEY (id),
  CONSTRAINT uq_oab_situation_periods_open_of_registration_id UNIQUE (open_of_registration_id),
  CONSTRAINT fk_oab_situation_periods_oab_registration_id_oab_registrations
    FOREIGN KEY (oab_registration_id) REFERENCES oab_registrations (id),
  CONSTRAINT ck_oab_situation_periods_valid_range CHECK (valid_to IS NULL OR valid_to > valid_from),
  INDEX ix_oab_situation_periods_oab_registration_id_valid_from (oab_registration_id, valid_from)
);
```

- **Sem índice único parcial no MySQL:** cada regra condicional é uma coluna gerada que vale `NULL` fora da regra, e `NULL` não colide no `UNIQUE`. As três regras da `0008`: uma inscrição ativa por seccional, uma principal ativa por advogado e **um período aberto por inscrição**; a `0009` acrescenta duas (abaixo).
- **O que o banco não barra:** dois períodos *fechados* que se sobrepõem. O MySQL não tem `EXCLUDE`, então o caso de uso trava a inscrição (`SELECT … FOR UPDATE`) antes de fechar e abrir períodos.
- **`verified` exige `verified_at` e `inscribed_at`:** uma inscrição só conta como verificada com a data da OAB.
- **Consulta "estava ativa em :data?"** usa `ix_oab_situation_periods_oab_registration_id_valid_from`:

```sql
SELECT 1 FROM oab_situation_periods
WHERE oab_registration_id = :id AND situation = 'active'
  AND valid_from <= :t AND (valid_to IS NULL OR valid_to > :t);
```

- Testes: `services/auth/tests/mysql/test_oab_migration.py` (backfill, as três regras, os CHECKs, a consulta por data, `DELETE` negado e o downgrade).

**Migration `0009` (#64, D-U6, [ADR-030](adr/0030-verificacao-da-oab.md))**, expand sem perda de dado:

```sql
ALTER TABLE oab_registrations
  ADD COLUMN verified_number VARCHAR(6) CHARACTER SET ascii COLLATE ascii_bin
    AS (CASE WHEN status = 'verified' THEN oab_number END) STORED,
  ADD COLUMN claim_user_id BIGINT AS (CASE WHEN status <> 'rejected' THEN user_id END) STORED,
  ADD CONSTRAINT uq_oab_registrations_oab_uf_verified_number_oab_kind
    UNIQUE (oab_uf, verified_number, oab_kind),
  ADD CONSTRAINT uq_oab_registrations_claim_user_id_oab_uf_oab_number_oab_kind
    UNIQUE (claim_user_id, oab_uf, oab_number, oab_kind),
  DROP INDEX uq_oab_registrations_oab_uf_oab_number_oab_kind;
ALTER TABLE users DROP INDEX uq_users_oab_uf_oab_number;
ALTER TABLE oab_situation_periods MODIFY situation
  ENUM('active','suspended','licensed','cancelled','transferred') NOT NULL;
```

- **Reivindicação:** a identidade `(UF, número, categoria)` vale só para a inscrição **verificada**. O número que outra conta já informou entra `pending`, e o operador decide qual conta é a dona (`rejected` na outra). A mesma pessoa não reivindica duas vezes a mesma inscrição; a rejeitada libera.
- **`transferred`** entra no fim do ENUM (ALTER instantâneo): a transferência de seccional (Lei 8.906/94, art. 10 §3º) encerra a principal de origem sem ser cancelamento. O operador faz pela CLI; a nova principal nasce `verified` com a data da primeira inscrição.
- **Categorias aceitas na entrada:** `principal` (cadastro) e `suplementar` (`POST /me/oab-registrations`, em outra UF que não a da principal). `transitoria` e `estagiario` ficam no ENUM e são recusadas (`422`).
- **Escrita dupla:** cadastro e transferência gravam a principal em `oab_registrations` e em `users.oab_*` na mesma transação. A leitura (`/me`) é só da tabela nova.
- **`situation` da inscrição** é o cache do período aberto: `active` só com período `active`; qualquer outro período deixa `inactive` com `ended_at`. A revisão trava a inscrição (`FOR UPDATE`), fecha o período aberto e abre o novo no mesmo instante.
- **GRANTs:** sem mudança (§7). A CLI do operador usa o `auth_svc`.
- **Downgrade:** converte `transferred` em `cancelled` e recria os dois UNIQUE antigos. Antes, recusa sem mudar nada se houver duplicata em `users` ou em `oab_registrations`, de qualquer status (§11).
- Testes: `services/auth/tests/mysql/test_oab_claims_migration.py` (DDL, reivindicações concorrentes, a segunda `verified` com 1062, revisões concorrentes com um só período aberto, o 1062 traduzido em erro de domínio e os dois downgrades).

### 5.14 `veriditi.tenants`, `person_tenants`, `organizations` e `organization_memberships` (dono: auth, #103)

Migration `0010` do auth (§12). Proposta do #100 e implementada na #103 (`20261208_0010_create_tenants_and_memberships.py`), conferida no MySQL 8.4 do `make db-test` (`tests/mysql/test_tenants_migration.py`). **Conta pessoal** (decisão de 2026-12-06): supertipo `tenants` com os subtipos `person_tenants` (PF) e `organizations` (PJ), e não uma `organizations.kind = 'personal'` (§14). No tenant pessoal o dono (`person_tenants.user_id`) é `admin` implícito, sem linha em `organization_memberships`. Papéis: só `admin` e `member` (ADR-026).

```sql
CREATE TABLE tenants (
  id         BIGINT      NOT NULL AUTO_INCREMENT,
  kind       ENUM('person','legal_entity') NOT NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_tenants PRIMARY KEY (id),
  CONSTRAINT uq_tenants_id_kind UNIQUE (id, kind)
);

CREATE TABLE person_tenants (
  tenant_id  BIGINT      NOT NULL,
  kind       ENUM('person','legal_entity') NOT NULL DEFAULT 'person',
  user_id    BIGINT      NOT NULL,
  created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_person_tenants PRIMARY KEY (tenant_id),
  CONSTRAINT uq_person_tenants_user_id UNIQUE (user_id),
  CONSTRAINT fk_person_tenants_tenant_id_kind_tenants FOREIGN KEY (tenant_id, kind) REFERENCES tenants (id, kind),
  CONSTRAINT fk_person_tenants_user_id_users FOREIGN KEY (user_id) REFERENCES users (id),
  CONSTRAINT ck_person_tenants_kind_is_person CHECK (kind = 'person')
);

CREATE TABLE organizations (
  tenant_id          BIGINT       NOT NULL,
  kind               ENUM('person','legal_entity') NOT NULL DEFAULT 'legal_entity',
  cnpj               CHAR(14) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  legal_name         VARCHAR(150) NOT NULL,
  trade_name         VARCHAR(120) NULL,
  created_by_user_id BIGINT       NOT NULL,
  created_at         DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at         DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_organizations PRIMARY KEY (tenant_id),
  CONSTRAINT uq_organizations_cnpj UNIQUE (cnpj),
  CONSTRAINT fk_organizations_tenant_id_kind_tenants FOREIGN KEY (tenant_id, kind) REFERENCES tenants (id, kind),
  CONSTRAINT fk_organizations_created_by_user_id_users FOREIGN KEY (created_by_user_id) REFERENCES users (id),
  CONSTRAINT ck_organizations_kind_is_legal_entity CHECK (kind = 'legal_entity'),
  CONSTRAINT ck_organizations_cnpj_format CHECK (REGEXP_LIKE(cnpj, '^[0-9A-Z]{12}[0-9]{2}$', 'c'))
);

CREATE TABLE organization_memberships (
  organization_id  BIGINT      NOT NULL,
  user_id          BIGINT      NOT NULL,
  role             ENUM('admin','member') NOT NULL,
  added_by_user_id BIGINT      NULL,
  created_at       DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at       DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  CONSTRAINT pk_organization_memberships PRIMARY KEY (organization_id, user_id),
  CONSTRAINT fk_organization_memberships_organization_id_organizations FOREIGN KEY (organization_id) REFERENCES organizations (tenant_id),
  CONSTRAINT fk_organization_memberships_user_id_users FOREIGN KEY (user_id) REFERENCES users (id),
  CONSTRAINT fk_organization_memberships_added_by_user_id_users FOREIGN KEY (added_by_user_id) REFERENCES users (id),
  INDEX ix_organization_memberships_user_id (user_id)
);

-- refresh_tokens (expand na migration do #103; NOT NULL no contract 0012, #105)
ALTER TABLE refresh_tokens
  ADD COLUMN tenant_id BIGINT NULL,
  ADD CONSTRAINT fk_refresh_tokens_tenant_id_tenants FOREIGN KEY (tenant_id) REFERENCES tenants (id),
  ADD INDEX ix_refresh_tokens_tenant_id_user_id (tenant_id, user_id);

-- Faixas disjuntas de ids (r2 da #103): ORG_TENANT_ID_FLOOR = 10^15
ALTER TABLE person_tenants
  ADD CONSTRAINT ck_person_tenants_tenant_id_is_user_id CHECK (tenant_id = user_id),
  ADD CONSTRAINT ck_person_tenants_personal_range CHECK (tenant_id < 1000000000000000);
ALTER TABLE organizations
  ADD CONSTRAINT ck_organizations_org_range CHECK (tenant_id >= 1000000000000000);
ALTER TABLE tenants AUTO_INCREMENT = 1000000000000000;  -- depois do backfill
```

- **Ids em duas faixas (r2):** o tenant pessoal tem **sempre** `tenants.id = users.id`, inserido com id explícito no cadastro e no backfill, e garantido por CHECK. As organizações usam o AUTO_INCREMENT de `tenants`, que começa em `ORG_TENANT_ID_FLOOR` = 10^15 (abaixo de 2^53, exato em JSON/JS).
  - Um INSERT explícito menor que o contador não o altera, e o contador persiste após reinício (MySQL 8.0+).
  - As FKs são `RESTRICT`, por isso o MySQL 8.4 aceita os CHECKs nessas colunas (testado no `make db-test`; ele recusaria com `CASCADE`/`SET NULL`).
  - A faixa abriu caminho para `PARTITION BY RANGE (tenant_id)`; a #101 escolheu `HASH`, e a faixa só serve ao CHECK e ao desenho.

- **`REGEXP_LIKE` em CHECK:** **aceito** pelo MySQL 8.4 (#103): `cnpj = 'abc'`, minúsculas ou letra nos dois últimos dígitos dão 3819. O model declara o CHECK com `.ddl_if(dialect="mysql")`, porque o SQLite dos testes não tem `REGEXP_LIKE`. O dígito verificador fica no código (`domain/cnpj.py`, #104).
- **Implementação (#103):**
  - o cadastro cria `tenants` + `person_tenants` na mesma transação do usuário e do código (`OrganizationRepository.create_personal_tenant`);
  - o login grava o tenant pessoal em `refresh_tokens.tenant_id` no `SessionIssuer`, fim comum do login com e sem MFA (`POST /login` direto, `mfa/verify` e o setup por `mfa_token`), e a rotação copia o do token atual. A `0012` (#105) manda para a conta pessoal os tokens sem tenant (emitidos entre a `0010` e o deploy daquele código) e torna a coluna `NOT NULL`;
  - usuário sem tenant pessoal (cadastro feito pelo código antigo na janela do deploy da `0010`) é **reparado** no login: `ensure_personal_tenant` cria o tenant com `id = user_id`, trata o 1062 de um login concorrente como "já existe", grava a auditoria `auth.tenant.personal_repaired` e um log `warning`;
  - o backfill da `0010` é idempotente (`INSERT … SELECT … WHERE NOT EXISTS`) e pode ser reexecutado;
  - o segundo vínculo do mesmo par vira `AlreadyMemberError` (PK; no MySQL o 1062 cita `PRIMARY`).
- **CNPJ alfanumérico:** 12 posições alfanuméricas + 2 dígitos verificadores numéricos, 14 caracteres, para inscrições novas a partir de julho de 2026; os CNPJs numéricos continuam válidos (IN RFB 2.229/2024; fontes: [SEFAZ-PE](https://www.sefaz.pe.gov.br/Noticias/Paginas/CNPJ-alfanum%C3%A9rico-entra-em-vigor-em-Julho-de-2026--e-exige-adequa%C3%A7%C3%A3o-de-sistemas-para-novas-inscri%C3%A7%C3%B5es.aspx) e [Agência Gov](https://agenciagov.ebc.com.br/noticias/202410/receita-federal-anuncia-que-cnpj-tera-letras-e-numeros-a-partir-de-julho-de-2026), consultadas em 2026-12-06). A data exata de início varia entre as fontes (1º ou 31 de julho de 2026); o modelo não depende dela.
- **`ix_refresh_tokens_tenant_id_user_id`** serve à FK e a "remover membro revoga as sessões dele no tenant": `UPDATE refresh_tokens SET revoked_at = :now, revoke_reason = … WHERE tenant_id = :t AND user_id = :u AND revoked_at IS NULL` (#104/#105). O motivo é `membership_removed`, no fim do ENUM (#104, migration `0011`), e a revogação roda na **mesma transação** do DELETE do vínculo.
- **Invariantes no caso de uso, não no banco:** todo tenant tem exatamente um subtipo (criado na mesma transação); toda organização tem ao menos um `admin`.
- **Lock da organização (#104), em dois passos, na mesma transação da mudança** (`OrganizationRepository.lock_organization`):
  1. `SELECT tenant_id FROM organizations WHERE tenant_id = :o FOR UPDATE`: a raiz do agregado. Um lock de registro único põe em fila toda mudança de membros da organização, sem depender de gap locks para isso. Organizações vizinhas ainda podem esperar uma pela outra (gap lock nos vínculos, §15);
  2. `SELECT user_id, role FROM organization_memberships WHERE organization_id = :o ORDER BY user_id FOR UPDATE` (prefixo da PK).

  O papel de quem pede e a contagem de admins saem **só** dessa leitura travada: em `REPEATABLE READ` ela vê o último COMMIT, e um SELECT simples decidiria com dado velho (o teste `xfail` de `test_s2_104_organizations_mysql.py` mostra a organização ficando sem admin). Os GRANTs da `0010` bastam (`FOR UPDATE` pede `SELECT` + `UPDATE` ou `DELETE`). Na recusa há ROLLBACK antes da auditoria.
- **Deadlock (1213):** o adapter desfaz a transação e o caso de uso repete a unidade inteira **uma** vez; se repetir, `503 try_again` com `Retry-After: 1`. O 1205 (lock wait timeout) não se repete.
- **Lock do contexto da sessão (#105)** (`OrganizationRepository.lock_membership_shared`), no refresh e no `POST /auth/context`, na mesma transação da escrita em `refresh_tokens`:
  1. `SELECT tenant_id FROM organizations WHERE tenant_id = :o FOR SHARE`;
  2. `SELECT role FROM organization_memberships WHERE organization_id = :o AND user_id = :u FOR SHARE`.

  A ordem é uma só, **organização → vínculo → `refresh_tokens`**, a mesma das mutações de membros, para não haver deadlock entre elas. Refreshes não se bloqueiam entre si; uma remoção ou troca de papel espera o refresh (e vice-versa), então o papel emitido é o último commitado e nenhuma sessão sobrevive à remoção. `FOR SHARE` pede só `SELECT`. Na conta pessoal não há vínculo para travar (o dono é `admin`). O deadlock tem o mesmo tratamento: um retry e `503 try_again`.
- **Refresh × troca de contexto (#105):** a rotação só revoga o token se o `tenant_id` ainda for o lido (`AND tenant_id = :lido`); com 0 linhas ela relê numa transação nova e decide: `rotated`/`reuse_detected` é reuso; outro motivo ou token expirado é `401`; token vivo em outro tenant repete a rotação uma vez. A troca usa `ix_refresh_tokens_user_id_revoked_at` (`WHERE user_id = :u AND family_id = :f AND revoked_at IS NULL AND expires_at > :now`) e 0 linhas é `401`. Um `UPDATE` que esperou a rotação alcança o sucessor (teste em `test_s2_105_context_mysql.py`). O refresh que lê o tenant antigo e não acha o vínculo revoga com `AND tenant_id = :lido`: se a sessão já voltou à conta pessoal, não revoga nada e relê (B1 do QA).

### 5.15 Tabelas de cliente por tenant (alvo; migrations em #107, #109 e #110)

Regra: **toda tabela com dado de cliente tem `tenant_id NOT NULL`, e a PK, toda UNIQUE e o índice de consulta começam por ele**; sem FK de nem para tabela particionada (erro 1506). O esquema de partição (#101) está no fim desta seção. **Todas as migrations abaixo já estão implementadas e ativas** (`payment 0004` e `0005` para #107/#108, `capture 0004` e `storage 0003` para #109, e `monitoring 0003` para #110); o resumo a seguir registra o **delta** aplicado sobre o DDL base das seções §5.5, §5.8, §5.9, §5.10 e §5.12 (expand/contract: `tenant_id` NULL → backfill pelo tenant pessoal → `NOT NULL` → troca de PK, UNIQUE, índices e `PARTITION BY`).

```sql
-- payment (#107): payment 0004 e 0005 sobre §5.8/§5.9
orders:        + tenant_id BIGINT NOT NULL  (user_id fica: comprador)
               PRIMARY KEY (tenant_id, id) + INDEX ix_orders_id (id)  -- id é UUID: o UNIQUE só de id seria 1503; busca por id sem tenant usa o índice comum
               PARTITION BY HASH(tenant_id) PARTITIONS 8
               UNIQUE uq_orders_tenant_id_idempotency_key (tenant_id, idempotency_key)           -- substitui uq_orders_user_id_idempotency_key
               UNIQUE uq_orders_tenant_id_provider_payment_id (tenant_id, provider_payment_id)   -- substitui uq_orders_provider_payment_id
               INDEX ix_orders_provider_payment_id (provider_payment_id)                         -- webhook sem tenant (#108, §15)
               INDEX ix_orders_tenant_id_created_at (tenant_id, created_at)                        -- substitui ix_orders_user_id_created_at
               FK fk_orders_package_id_credit_packages: sai na 0004 (orders é particionada; vira referência lógica) e ix_orders_package_id sai junto
credit_wallets: user_id → tenant_id (RENAME COLUMN na 0004), PK (tenant_id)  -- NÃO particionada (1 linha por tenant)
credit_ledger: + tenant_id BIGINT NOT NULL, user_id → actor_user_id BIGINT NOT NULL (RENAME COLUMN na 0004)
               PRIMARY KEY (tenant_id, id), INDEX ix_credit_ledger_id (id)   -- InnoDB exige o AUTO_INCREMENT como 1ª coluna de algum índice (erro 1075); confirmado no spike do #101
               PARTITION BY HASH(tenant_id) PARTITIONS 8
               UNIQUE uq_credit_ledger_tenant_id_reason_reference_id (tenant_id, reason, reference_id)  -- substitui uq_credit_ledger_reason_reference_id: compra, débito e estorno do #24
               INDEX: a PK (tenant_id, id) já atende o extrato paginado; sai ix_credit_ledger_user_id_id
               FK fk_credit_ledger_user_id_credit_wallets: sai na 0004 (tabela particionada); integridade no código + teste de reconciliação (#107)
-- capture (#109): capture 0004 sobre §5.12
captures:       user_id → created_by_user_id BIGINT NOT NULL (RENAME COLUMN), + tenant_id BIGINT NOT NULL (backfill = created_by_user_id)
                PRIMARY KEY (tenant_id, id) + INDEX ix_captures_id (id)  -- id UUID; PARTITION BY HASH(tenant_id) PARTITIONS 8
                UNIQUE uq_captures_tenant_id_idempotency_key (tenant_id, idempotency_key)  -- substitui uq_captures_user_id_idempotency_key
                INDEX ix_captures_tenant_id_requested_at_id (tenant_id, requested_at, id)  -- substitui ix_captures_user_id_requested_at_id
                author_oab_* (snapshot do DER): ficou FORA da #109 (§15)
-- storage (#109): storage 0003 sobre §5.10
evidences:      user_id → created_by_user_id BIGINT NOT NULL (RENAME COLUMN), + tenant_id BIGINT NOT NULL (backfill = created_by_user_id)
                PRIMARY KEY (tenant_id, id) + INDEX ix_evidences_id (id)  -- id UUID; PARTITION BY HASH(tenant_id) PARTITIONS 8
                INDEX ix_evidences_tenant_id_created_at_id (tenant_id, created_at, id)     -- substitui ix_evidences_user_id_created_at_id
                UNIQUE uq_evidences_tenant_id_capture_id (tenant_id, capture_id)   -- substitui uq_evidences_capture_id (1503 com a tabela particionada)
evidence_files: sem tenant_id, NÃO particionada: herda o tenant da prova pelo evidence_id, sem fk_evidence_files_evidence_id_evidences (evidences é particionada: 1506); INDEX ix_evidence_files_evidence_id (evidence_id) no lugar da FK
                INDEX ix_evidence_files_sha256 (sha256)   -- EXCEÇÃO: verificação pública sem tenant (RF17)
-- monitoring (#110): monitoring 0003 sobre §5.5
audit_events:   + tenant_id BIGINT NULL, INDEX ix_audit_events_tenant_id_occurred_at (tenant_id, occurred_at), INDEX ix_audit_events_tenant_id_id (tenant_id, id)
```

Exceções à regra, justificadas:

| Tabela / índice | Por quê |
|---|---|
| `users`, `oab_registrations`, `oab_situation_periods`, `email_verification_codes`, `password_reset_tokens`, `user_mfa`, `mfa_recovery_codes`, `mfa_challenges` | Dado da **pessoa**, não do tenant (a inscrição na OAB acompanha o advogado entre organizações) |
| `refresh_tokens.tenant_id` nasceu NULL (`0010`) | Expand/contract: virou `NOT NULL` na `0012` (#105), depois que o código passou a gravá-lo sempre |
| `audit_events.tenant_id` NULL | Eventos sem tenant (cadastro, login com falha), #110 |
| `credit_packages` (`capture_prices` não implementada) | Catálogo global (`credit_packages` existe; `capture_prices` ficou só no DER) |
| `operational_logs` | Planejada como log técnico dos serviços sem dado de cliente (#35); **não implementada** nesta entrega |
| `payment_webhook_events` | Sem dado de cliente na linha: guarda apenas `provider`, `provider_payment_id` e estado da fila de webhooks (#23) |
| `notifications_sent`, `<serviço>_outbox` | Sem dado de cliente na linha relacional; o `tenant_id` (quando aplicável) vai no payload JSON do evento (#37) |
| `evidence_files` | Herda o tenant da prova pelo `evidence_id` (referência lógica, sem FK) e não é particionada (#101): não tem consulta por tenant, e a verificação pública por `sha256` fica numa sonda só |
| `ix_evidence_files_sha256` | A verificação pública (RF17) não conhece o tenant; como `evidence_files` não é particionada, é uma sonda só. O passo seguinte (prova pelo `evidence_id`) usa o `INDEX (id)` de `evidences` e lê uma sonda por partição |
| webhook por `provider_payment_id` | O provedor não devolve o tenant. **#108:** o webhook usa o `external_reference` (`<tenant_id>:<order_id>`) ou, sem ele, acha o tenant na própria linha do pedido por `ix_orders_provider_payment_id` (uma sonda por partição); dois tenants com o mesmo id do provedor é ambíguo e falha fechado, sem creditar ninguém (§15) |

#### Esquema de partição (#101, detalhamento da ADR-027)

Decisão: **`PARTITION BY HASH(tenant_id) PARTITIONS 8`** em `credit_ledger`, `orders`, `captures` e `evidences`. Não particionam: `credit_wallets` (1 linha por tenant), `evidence_files`, `tenants` e subtipos, e os catálogos. A cláusula e o N vêm de `veriditi_common.tenant_partitioning`. Evidência: `docs/spikes/101-particionamento-tenant.md` (MySQL 8.4.13); a suíte `libs/python/common/tests/mysql/test_tenant_partitioning.py` repete as provas no `make db-test`.

| Regra do MySQL 8.4 | Efeito no desenho | Erro |
|---|---|---|
| Toda UNIQUE, inclusive a PK, contém `tenant_id` | PK `(tenant_id, id)`; UNIQUE `(tenant_id, …)`; idempotência por tenant; `UNIQUE (id)` ou `UNIQUE (capture_id)` sozinhos são impossíveis | 1503 |
| Sem FK de nem para tabela particionada | Referências lógicas, com teste de reconciliação no código; `evidence_files.evidence_id` e `orders.package_id` perdem a FK | 1506 |
| `AUTO_INCREMENT` exige índice com a coluna em 1ª posição | `credit_ledger`: PK `(tenant_id, id)` + `INDEX (id)`; o contador é da tabela, não do tenant | 1075 |
| Teto de 8192 partições por tabela (subpartições contam) | 8 partições; nada de uma partição por pessoa | |
| HASH poda só por igualdade ou lista menor que N | Toda consulta de cliente leva `tenant_id = :t` (RNF09); `BETWEEN` em `tenant_id` não poda | |

- **Poda medida:** com `WHERE tenant_id = :t`, pela PK e pela UNIQUE, o `EXPLAIN` mostra **uma** partição (tenant pessoal e organização). Sem `tenant_id` (webhook por `provider_payment_id`, busca por `id` UUID, cursor só por `id`), mostra as 8.
- **Exigência 3 do cliente:** com HASH tenants dividem partição (o 1 e o 9 caem na mesma). A "partição exclusiva por organização" da ADR-027 **não ocorre**; o isolamento é lógico (filtro por `tenant_id`) e todas ficam no banco `veriditi`. A limitação segue registrada na ADR-027 e pendente de confirmação com o cliente.
- **Rotina de partição por organização:** **não se aplica** ao esquema escolhido. A criação de organização (#104) não chama rotina, e o critério da #101 fica marcado como "não se aplica" com esta justificativa. Se o cliente exigir exclusividade, a troca para LIST/RANGE por organização (rotina idempotente e auditada, chamada em `create_organization`) é nova decisão.
- **Mudar N:** `ADD PARTITION`/`COALESCE PARTITION` copiam a tabela (2,2 s e 1,7 s para 200 mil linhas no spike; cresce com o volume), sem `LOCK=NONE` (1845); `REORGANIZE` não serve a HASH (1510). N é decidido na criação.
- **Webhook do PIX sem tenant:** varre as 8 partições (`partitions` com p0..p7). **Decidido na #108:** índice comum `ix_orders_provider_payment_id` (uma sonda por partição, como no spike) e o tenant lido da linha do pedido. A tabela de roteamento não particionada `provider_payment_id → tenant_id` fica para quando o volume pedir.
- **Migração de tabela com dados** (#107, #109): um `ALTER` só, com `DROP FOREIGN KEY`, troca de PK/UNIQUE/índices e `PARTITION BY` ao fim, sem vírgula antes dele; copia a tabela e bloqueia escrita (1,4 s para 200 mil linhas). Downgrade: `REMOVE PARTITIONING` e a volta das chaves.
- **Grants:** só o `migrator` (`ALTER`, `DROP`) roda `ALTER ... PARTITION`; `payment_svc`, `capture_svc` e `storage_svc` seguem com `SELECT/INSERT/UPDATE/DELETE` por tabela, e o GRANT sobrevive ao `ALTER`. Nada a mudar em `docker/mysql/init`.

## 6. Índices e as consultas que eles atendem

Regra: **nenhum índice sem uma consulta real**. As chaves primárias simples e os índices redundantes de FKs já cobertas por prefixo não aparecem; todos os índices abaixo estão ativos nas migrations e nos models atuais.

| Índice | Consulta / finalidade | Issue |
|---|---|---|
| `uq_users_email` | Login: `SELECT id, password_hash, status FROM users WHERE email = :email`. No cadastro, a violação do UNIQUE vira 409 sem SELECT prévio | #7, #9 |
| `uq_users_cpf_hmac` | Cadastro: o INSERT com o HMAC do CPF; a violação vira `409 cpf_already_registered`, sem SELECT prévio | #60 |
| `uq_oab_registrations_oab_uf_verified_number_oab_kind` | Revisão do operador: a segunda `verified` do mesmo número vira `409 oab_already_verified` (na CLI, erro). A consulta por inscrição verificada (`WHERE oab_uf = :uf AND verified_number = :n`) usa o mesmo índice. Substitui o `uq_users_oab_uf_oab_number` (retirado na `0009`) | #64 |
| `uq_oab_registrations_claim_user_id_oab_uf_oab_number_oab_kind` | `POST /me/oab-registrations` e cadastro: a mesma pessoa reivindicando de novo vira `409 oab_already_claimed` | #64 |
| `uq_oab_registrations_active_of_user_id_oab_uf` | Coluna gerada: garante no máximo uma inscrição ativa por seccional para o usuário | #64 |
| `uq_oab_registrations_principal_of_user_id` | Coluna gerada: garante no máximo uma inscrição principal ativa por advogado | #64 |
| `ix_oab_registrations_user_id` | Listagem das inscrições do advogado (`/me`, `/me/oab-registrations`) e índice da FK para `users` | #64 |
| `uq_oab_situation_periods_open_of_registration_id` | Coluna gerada: garante no máximo um período aberto (`valid_to IS NULL`) por inscrição | #64 |
| `ix_oab_situation_periods_oab_registration_id_valid_from` | Consulta histórica "estava ativa em `:t`?" e índice da FK para `oab_registrations` | #64 |
| `ix_email_verification_codes_user_id_consumed_at` | Código ativo: `SELECT … WHERE user_id = :uid AND consumed_at IS NULL AND purpose = :p ORDER BY id DESC LIMIT 1 FOR UPDATE`. Invalidar os anteriores e cooldown/limite de reenvio | #8 |
| `uq_refresh_tokens_token_hash` | Refresh, troca de contexto e logout: `SELECT … FROM refresh_tokens WHERE token_hash = :h FOR UPDATE` | #9, #105 |
| `ix_refresh_tokens_user_id_revoked_at` | Reuso detectado, troca de contexto e reset de senha: revoga sessões vivas (`WHERE user_id = :uid AND revoked_at IS NULL`) ou busca por `(user_id, family_id)` | #9, #19, #105 |
| `ix_refresh_tokens_tenant_id_user_id` | Remover ou sair da organização revoga as sessões do usuário no tenant (`WHERE tenant_id = :t AND user_id = :u AND revoked_at IS NULL`); também serve à FK | #103, #104, #105 |
| `uq_password_reset_tokens_token_hash` | Reset: `UPDATE password_reset_tokens SET consumed_at = :now WHERE token_hash = :h AND consumed_at IS NULL AND expires_at > :now` | #19 |
| `ix_password_reset_tokens_user_id_consumed_at` | Novo pedido invalida os anteriores: `UPDATE password_reset_tokens SET consumed_at = :now WHERE user_id = :uid AND consumed_at IS NULL` | #19 |
| `uq_mfa_recovery_codes_user_id_code_hash` | Consumo atômico do código de recuperação (`WHERE user_id = :u AND code_hash = :h AND used_at IS NULL`) e índice da FK | #18 |
| `ix_mfa_challenges_user_id` | Índice da FK de `mfa_challenges` para `users` | #18 |
| `uq_tenants_id_kind` | Alvo das FKs compostas `(tenant_id, kind)` dos subtipos `person_tenants` e `organizations` | #103 |
| `uq_person_tenants_user_id` | Lookup da conta pessoal do usuário (`WHERE user_id = :u`) e unicidade 1:1 com `users` | #103 |
| `uq_organizations_cnpj` | Criar organização: o INSERT; a violação vira `409 cnpj_already_registered` sem SELECT prévio | #103, #104 |
| `ix_organization_memberships_user_id` | "Minhas organizações" (`GET /organizations`, `GET /me`): `SELECT … FROM organization_memberships WHERE user_id = :uid`; também serve à FK | #103, #104, #105 |
| PK `(organization_id, user_id)` de `organization_memberships` | Lock da organização antes de mudar membros: `SELECT … WHERE organization_id = :o ORDER BY user_id FOR UPDATE` (§5.14); também a lista de membros | #104 |
| `uq_notifications_sent_idempotency_key` | Reserva idempotente: `INSERT …`; violação evita reenvio para a mesma chave | #6 |
| `uq_credit_packages_code` | Pedido: `SELECT … FROM credit_packages WHERE code = :code AND active` | #21 |
| `uq_orders_tenant_id_idempotency_key` | Pedido idempotente no tenant ativo: `SELECT … WHERE tenant_id = :t AND idempotency_key = :k` (substituiu `uq_orders_user_id_idempotency_key` na `payment 0005`) | #22, #107 |
| `uq_orders_tenant_id_provider_payment_id` | Confirmação e unicidade por tenant do pagamento no provedor (substituiu `uq_orders_provider_payment_id` na `payment 0005`) | #107, #108 |
| `ix_orders_tenant_id_created_at` | Pedidos do tenant ativo (histórico de compras): `WHERE tenant_id = :t ORDER BY created_at DESC` (substituiu `ix_orders_user_id_created_at` na `payment 0005`) | #22, #107 |
| `ix_orders_id` | Busca por `id` UUID sem `tenant_id` (uma sonda por partição; o UNIQUE só de `id` dá erro 1503) | #107 |
| `ix_orders_provider_payment_id` | Webhook do PIX sem `tenant_id` e sem `external_reference`: `WHERE provider_payment_id = :p LIMIT 2` (uma sonda por partição) | #108 |
| `uq_credit_ledger_tenant_id_reason_reference_id` | Um crédito por pedido, um débito e um estorno por captura no tenant (substituiu `uq_credit_ledger_reason_reference_id` na `payment 0005`) | #73, #24, #107 |
| PK `(tenant_id, id)` de `credit_ledger` | Extrato paginado: `SELECT … WHERE tenant_id = :t [AND id < :cursor] ORDER BY id DESC LIMIT :n` (substituiu `ix_credit_ledger_user_id_id` na `payment 0005`) | #73, #24, #107 |
| `ix_credit_ledger_id` | Nenhuma consulta direta: exigência do InnoDB para `AUTO_INCREMENT` em tabela com PK `(tenant_id, id)` (erro 1075) | #107 |
| `uq_payment_webhook_events_provider_provider_payment_id` | Upsert de webhook por `(provider, provider_payment_id)`, reabrindo a linha a cada aviso novo | #23 |
| `ix_payment_webhook_events_processed_at_id` | Reconciliador de webhooks pendentes: `WHERE processed_at IS NULL AND received_at < :before AND attempts < :max ORDER BY id LIMIT :n` | #23 |
| `uq_captures_tenant_id_idempotency_key` | Pedido de captura idempotente no tenant ativo (`WHERE tenant_id = :t AND idempotency_key = :k`; substituiu `uq_captures_user_id_idempotency_key` na `capture 0004`) | #29, #109 |
| `ix_captures_tenant_id_requested_at_id` | Capturas do tenant ativo, mais recentes primeiro, com cursor `(requested_at, id)` (substituiu `ix_captures_user_id_requested_at_id` na `capture 0004`) | #29, #109 |
| `ix_captures_id` | Busca pelo worker por `id` UUID sem `tenant_id` (uma sonda por partição) | #109 |
| `uq_evidences_tenant_id_capture_id` | Uma prova por captura no tenant: `WHERE tenant_id = :t AND capture_id = :c` (substituiu `uq_evidences_capture_id` na `storage 0003`) | #27, #109 |
| `ix_evidences_tenant_id_created_at_id` | Provas do tenant ativo (RF16, RF26): `WHERE tenant_id = :t [AND (created_at, id) < (:c, :id)] ORDER BY created_at DESC, id DESC LIMIT :n` (substituiu `ix_evidences_user_id_created_at_id` na `storage 0003`) | #28, #109 |
| `ix_evidences_id` | Busca por `id` UUID sem `tenant_id` (uma sonda por partição) | #109 |
| `uq_evidence_files_evidence_id_kind` | No máximo um arquivo de cada `kind` por prova | #27 |
| `uq_evidence_files_object_key` | Unicidade da chave do objeto no bucket `evidences` | #27 |
| `ix_evidence_files_evidence_id` | Arquivos de uma prova (`WHERE evidence_id = :e`); substitui o índice da FK que saiu na `storage 0003` | #109 |
| `ix_evidence_files_sha256` | Verificação pública por hash (RF17): `WHERE sha256 = :h` acha o arquivo ou o manifest (uma sonda só, pois `evidence_files` não é particionada) | #27, #28, #109 |
| `uq_<serviço>_outbox_event_id` (`auth`, `notification`, `payment`, `capture`, `storage`) | Unicidade do `event_id` gravado na outbox de cada produtor | #37 |
| `ix_<serviço>_outbox_published_at_id` (`auth`, `notification`, `payment`, `capture`, `storage`) | Relay (`WHERE published_at IS NULL ORDER BY id LIMIT 100 FOR UPDATE SKIP LOCKED`) e limpeza em lotes (`WHERE published_at IS NOT NULL AND published_at < :cutoff ORDER BY id LIMIT 1000`) | #37 |
| `uq_audit_events_event_id` | Ingestão idempotente: `INSERT …`; `IntegrityError` → 202 sem duplicar | #5 |
| `uq_audit_events_hash` | Cada elo da cadeia é único; um hash repetido denuncia cópia de evento | #34 |
| `ix_audit_events_actor_id_occurred_at` | `GET /internal/events?actor_id=&from=&to=`: `WHERE actor_id = :uid AND occurred_at >= :from AND occurred_at < :to AND id > :after ORDER BY id LIMIT :n` | #5, #34 |
| `ix_audit_events_action_occurred_at` | `GET /internal/events?action=&from=&to=`: `WHERE action = :a AND occurred_at >= :from AND occurred_at < :to AND id > :after ORDER BY id LIMIT :n` | #5 |
| `ix_audit_events_actor_id_id` | Histórico do próprio usuário (`GET /api/audit/me`, RF20): `WHERE actor_id = :uid [AND id < :cursor] ORDER BY id DESC LIMIT :n`, sem filesort | #34 |
| `ix_audit_events_resource_type_resource_id` | Linha do tempo de um recurso: `GET /internal/events?resource_type=evidence&resource_id=:id` | #34, #28 |
| `ix_audit_events_tenant_id_occurred_at` | Trilha do tenant por período: `GET /internal/events?tenant_id=&from=&to=`: `WHERE tenant_id = :t AND occurred_at >= :from AND occurred_at < :to` | #110 |
| `ix_audit_events_tenant_id_id` | Trilha do tenant paginada (`GET /api/audit/tenant`): `WHERE tenant_id = :t [AND id < :cursor] ORDER BY id DESC LIMIT :n` | #110 |

Índices que **não** existem, e por quê:
- `refresh_tokens.family_id`: a troca de contexto filtra por `(user_id, revoked_at)` (`ix_refresh_tokens_user_id_revoked_at`) e confere `family_id` nas poucas sessões vivas do usuário.
- `notifications_sent.status` e `created_at`: a limpeza periódica do #35 não foi implementada nesta entrega.
- `audit_events.occurred_at` sozinho: o `GET /internal/events` só com `from`/`to` varre a PK até completar o `limit`. A rota é interna; um keyset `(occurred_at, id)` fica para o volume do RF20 (#34).
- `ix_orders_package_id`: saiu na `payment 0004` junto com `fk_orders_package_id_credit_packages` (nenhuma consulta filtra por pacote, e `orders` é particionada).

## 7. Matriz de posse e privilégios

**Regra de ouro:** um serviço **nunca** lê ou escreve tabela de outro. Se o `capture` precisa do preço, pergunta ao `payment` pela API (ou usa sua configuração local no caso dos preços de captura). Por isso **não há FOREIGN KEY entre tabelas de serviços diferentes**: `orders.user_id`, por exemplo, é referência lógica. Dentro do mesmo serviço, FK é obrigatória (exceto em tabelas particionadas, erro 1506).

| Tabela | Banco | Dono (escrita) | Usuário de runtime | Privilégios | Sprint |
|---|---|---|---|---|---|
| `users` | veriditi | auth | `auth_svc` | SELECT, INSERT, UPDATE (**sem DELETE**: usuário vira `blocked`) | 1 |
| `email_verification_codes`, `refresh_tokens` | veriditi | auth | `auth_svc` | SELECT, INSERT, UPDATE, DELETE (expurgo de expirados) | 1 |
| `password_reset_tokens` | veriditi | auth | `auth_svc` | SELECT, INSERT, UPDATE, DELETE (expurgo de expirados) | 2 |
| `oab_registrations`, `oab_situation_periods` | veriditi | auth | `auth_svc` | SELECT, INSERT, UPDATE (**sem DELETE**: inscrição encerrada vira histórico; o período só ganha `valid_to`) | 2 |
| `tenants`, `person_tenants`, `organizations` | veriditi | auth | `auth_svc` | SELECT, INSERT, UPDATE (**sem DELETE**: o tenant é dono de pedidos, ledger e provas) | 2 |
| `organization_memberships` | veriditi | auth | `auth_svc` | SELECT, INSERT, UPDATE, DELETE (remover membro; o histórico fica em `audit_events`) | 2 |
| `user_mfa`, `mfa_recovery_codes`, `mfa_challenges` | veriditi | auth | `auth_svc` | SELECT, INSERT, UPDATE (**sem DELETE**) | 2 |
| `notifications_sent` | veriditi | notification | `notification_svc` | SELECT, INSERT, UPDATE (**sem DELETE**) | 1 |
| `credit_packages` | veriditi | payment | `payment_svc` | SELECT (o catálogo muda por migration) | 1 (REQ05) |
| `orders`, `credit_wallets` | veriditi | payment | `payment_svc` | SELECT, INSERT, UPDATE (**sem DELETE**: pedido muda de status) | 1 (REQ05) |
| `credit_ledger` | veriditi | payment | `payment_svc` | SELECT, INSERT (**append-only**) | 1 (REQ05) |
| `payment_webhook_events` | veriditi | payment | `payment_svc` | SELECT, INSERT, UPDATE (**sem DELETE**; fila dos avisos do provedor, sem dado de cliente) | 2 (#23) |
| `captures` | veriditi | capture | `capture_svc` | SELECT, INSERT, UPDATE (**sem DELETE**: muda de status) | 2 |
| `evidences`, `evidence_files` | veriditi | storage | `storage_svc` | SELECT, INSERT (provas nunca mudam) | 2 |
| `auth_outbox`, `notification_outbox`, `payment_outbox`, `capture_outbox`, `storage_outbox` | veriditi | cada produtor (`monitoring` só consome) | `auth_svc`, `notification_svc`, `payment_svc`, `capture_svc`, `storage_svc` | SELECT, INSERT, UPDATE, DELETE (o relay marca `published_at`; a limpeza apaga linhas publicadas há mais de 7 dias) | 2 (#37) |
| `audit_events` | veriditi_logs | monitoring | `veriditi_logs_writer` | SELECT, INSERT (**append-only**, ADR-015) | 1 |
| `audit_chain_head` | veriditi_logs | monitoring | `veriditi_logs_writer` | SELECT, UPDATE (uma linha, criada pela migration; sem INSERT nem DELETE) | 2 |
| `operational_logs` *(não implementada nesta entrega)* | veriditi_logs | monitoring | — | prevista no #35 (retenção de logs operacionais); sem tabela nem GRANT no código atual | backlog (#35) |

Nenhuma tabela é lida por outro serviço. O `tenant_id` em payment, capture, storage e monitoring é referência lógica a `tenants.id`; `user_id`, `actor_user_id` e `created_by_user_id`, a `users.id`. Os privilégios de `orders`, `credit_wallets`, `credit_ledger`, `captures` e `evidences` não mudam com o `tenant_id`; o `ALTER ... PARTITION` roda no `migrator`, que já tem `ALTER` e `DROP` (#101): nenhum usuário novo e nenhum privilégio a mais para os de runtime.

## 8. Object Storage (MinIO)

| Bucket | Chave | Retenção | Acesso |
|---|---|---|---|
| `evidences` | `tenants/{tenant_id}/{capture_id}/{kind}.{ext}` e `…/manifest.json` (#109; leitura também aceita o prefixo legado `{user_id}/…` no tenant pessoal) | Object Lock **COMPLIANCE**, `EVIDENCE_RETENTION_DAYS` (padrão `1825` = 5 anos no `init.sh`; `1` dia em dev no `docker-compose.yml`) | só `storage` |
| `log-archive` *(não implementado)* | `operational/{yyyy}/{mm}/{dd}/{lote}.jsonl.gz` (previsto) | 1 ano | #35 não implementado |
| `backups` (destino S3 externo) | `BACKUP_S3_BUCKET/evidences` (espelho via `docker/minio/backup.sh` / `make backup-evidences`); `mysql/{db}/{data}.sql.gz` previsto, não implementado | conforme bucket de destino | operador (`cron` externo) |

O MySQL guarda só os metadados do arquivo (`object_key`, `version_id`, `sha256`, `size_bytes`). Blob no MySQL é proibido.

O bucket `evidences` é criado pelo `minio-init` (`docker/minio/init.sh`) com Object Lock COMPLIANCE e o usuário `storage-svc`, cuja policy (`docker/minio/policies/storage-svc.json`) grava, lê, lista e aborta envios em partes (o que nunca virou objeto), mas nunca apaga nem afrouxa a retenção. Em dev a retenção é de 1 dia (`EVIDENCE_RETENTION_DAYS=1`). O espelhamento `make backup-evidences` (`docker/minio/backup.sh`) copia `evidences` para `BACKUP_S3_BUCKET` com `mc mirror --preserve` (para agendamento externo em `cron`). O bucket `log-archive` (#35) e a rotina automatizada de backup MySQL (#37) não foram implementados nesta entrega.

## 9. Convenções

| Tema | Regra | Por quê |
|---|---|---|
| Nomes | `snake_case`, tabela no plural, PK `id`, FK `<entidade>_id`. Constraints pela `naming_convention`: `pk_<tabela>`, `uq_<tabela>_<cols>`, `ix_<tabela>_<cols>`, `fk_<tabela>_<cols>_<referida>`, `ck_<tabela>_<nome>` | Previsível; o Alembic compara e remove constraints de forma confiável. Toda CHECK precisa de `name=` |
| Identificadores | `BIGINT AUTO_INCREMENT` para entidades internas; **UUID `CHAR(36)`** para o que aparece na URL (`orders`, `captures`, `evidences`) | UUID impede enumerar provas de outros usuários |
| Datas | `DATETIME(6)` sempre em **UTC** (ADR-021); a conversão de fuso acontece só na web | Precisão exigida pela ADR-001; fuso no banco gera ambiguidade |
| Dinheiro | `INT` em centavos | `FLOAT` gera erro de arredondamento |
| Segredos | Códigos, tokens e recovery codes só como hash `CHAR(64)` hex; segredo TOTP cifrado (`VARBINARY`) | Um vazamento do banco não entrega sessões |
| Texto gerado por código | Hashes, UUIDs e chaves de idempotência em `CHARACTER SET ascii COLLATE ascii_bin` | Ocupa 64 bytes em vez de até 256 em `utf8mb4`, e a comparação é exata (byte a byte) |
| Status | `ENUM` pequeno e estável; mudança via migration | Integridade no próprio banco |
| Charset | `utf8mb4` / `utf8mb4_0900_ai_ci`, InnoDB | Acentos e emojis; transações e locks de linha |
| Exclusão | Provas, ledger e auditoria **nunca** são apagados (append-only); usuário removido vira `status = 'blocked'` + anonimização (LGPD) | Valor probatório e rastreabilidade |
| Concorrência | Atualização condicional (`WHERE status = 'pending'`, `WHERE balance >= n`) em vez de ler e depois gravar | Evita condição de corrida sem locks longos |
| FK | Dentro do serviço, sempre, com `RESTRICT` (padrão); entre serviços, nunca | Posse por serviço (seção 7) |

### Tipos em `veriditi_common.db_types`

Os models usam estes tipos. Eles mantêm o mesmo comportamento no MySQL e no SQLite dos testes:

| Tipo | MySQL | SQLite | Regra |
|---|---|---|---|
| `BigIntPK` | `BIGINT` | `INTEGER` | Só `INTEGER PRIMARY KEY` autoincrementa no SQLite |
| `UTCDateTime()` | `DATETIME(6)` | `DATETIME` | Recusa datetime naive, grava UTC e devolve aware em UTC |
| `UtcNow()` (`server_default`) | `CURRENT_TIMESTAMP(6)` | `STRFTIME(… 'now')` | Sessão MySQL em UTC (`create_service_engine`) |
| `utcnow()` | — | — | `default=` / `onupdate=` do lado Python |
| `HashHex()` | `CHAR(64)` ascii_bin | `CHAR(64)` | Normaliza para minúsculas e valida o hex |
| `UUIDStr()` | `CHAR(36)` ascii_bin | `CHAR(36)` | O `sa.Uuid` geraria `CHAR(32)` sem hífens |
| `ascii_string(n)` | `VARCHAR(n)` ascii_bin | `VARCHAR(n)` | Chaves geradas por código |
| `VarBinary(n)` | `VARBINARY(n)` | `BLOB` | Recusa mais de `n` bytes. No MySQL o valor viaja em hex dentro de `UNHEX(...)`: o aiomysql 0.3.2 quebra ao escapar `bytes` com o PyMySQL 1.2 ([PyMySQL#1274](https://github.com/PyMySQL/PyMySQL/issues/1274)) |
| `str_enum(Enum, "status")` | `ENUM(...)` | `VARCHAR` + `ck_<tabela>_status` | Grava o valor (`"active"`), não o nome |

Cada serviço declara a própria `Base` com `metadata = make_metadata()` (`veriditi_common.db`).

## 10. Usuários MySQL e scripts de init

| Usuário | Para quê | Criado em |
|---|---|---|
| `root` | Só o initdb e a administração | imagem `mysql` |
| `migrator` | Alembic de todos os serviços: DDL + DML em `veriditi.*` e `veriditi_logs.*` `WITH GRANT OPTION` | `02-service-users.sh` |
| `auth_svc`, `notification_svc`, `payment_svc`, `storage_svc`, `capture_svc` | Runtime dos serviços do Banco Central | `02-service-users.sh` |
| `veriditi_logs_writer` | Runtime do monitoring | `02-service-users.sh` |

- `docker/mysql/init/01-logs-db.sql`: fixa a collation do `veriditi` e cria o `veriditi_logs`.
- `docker/mysql/init/02-service-users.sh`: cria os usuários com as senhas de `DB_MIGRATOR_PASSWORD`, `AUTH_DB_PASSWORD`, `NOTIFICATION_DB_PASSWORD`, `PAYMENT_DB_PASSWORD`, `STORAGE_DB_PASSWORD`, `CAPTURE_DB_PASSWORD` e `LOGS_DB_PASSWORD`. Num volume que já existia, o `payment_svc`, o `storage_svc` e o `capture_svc` são criados reaplicando o script (`docker compose exec mysql bash /docker-entrypoint-initdb.d/02-service-users.sh`), sem `make reset`.
  - É `.sh` porque o initdb não expande `${VAR}` em `.sql`. O arquivo não é executável, para que o entrypoint faça `source` e exponha o `docker_process_sql`.
  - Falha o container se faltar uma senha ou se ela tiver `'` ou `\`.
  - Pode ser reaplicado (`CREATE USER IF NOT EXISTS` + `ALTER USER`): `docker compose exec mysql bash /docker-entrypoint-initdb.d/02-service-users.sh`.
- Os scripts **só rodam com o volume vazio**. Depois de mudá-los: `docker compose down -v`.
- Se o init falhar (senha faltando ou com `'`/`\`), o MySQL reinicia com o datadir já criado e **não roda o init de novo**. Por isso o healthcheck do compose exige que os sete usuários existam em vez de só responder ao ping: o `mysql` fica `unhealthy` e os `*-migrate` não chegam a rodar com erro 1045. Corrija o `.env` e rode `make reset`.
- O initdb **não concede nenhum privilégio de tabela**. As tabelas ainda não existem nessa hora, e o MySQL só aceita GRANT de SELECT/INSERT em tabela existente. Cada GRANT nasce na migration que cria a tabela (seção 11).
- Um usuário sem nenhum privilégio num banco **nem consegue conectar** a ele (erro 1044). Por isso o `<serviço>-migrate` precisa terminar antes de o serviço subir.

Cada container recebe as próprias variáveis `DB_USER`, `DB_PASSWORD` e `DB_NAME` (`ServiceSettings.database_url`), além de `DB_MIGRATOR_USER` e `DB_MIGRATOR_PASSWORD` no container de migração (`ServiceSettings.migration_database_url`). O `docker-compose.yml` mapeia as senhas para `DB_PASSWORD` de cada serviço: `AUTH_DB_PASSWORD` → `auth`, `NOTIFICATION_DB_PASSWORD` → `notification`, `PAYMENT_DB_PASSWORD` → `payment`, `STORAGE_DB_PASSWORD` → `storage`, `CAPTURE_DB_PASSWORD` → `capture` (e `capture-worker`, via `*capture-env`) e `LOGS_DB_PASSWORD` → `monitoring` (com `DB_NAME=veriditi_logs`). Os **seis** têm um `<serviço>-migrate` (`auth-migrate`, `notification-migrate`, `payment-migrate`, `storage-migrate`, `capture-migrate`, `monitoring-migrate`), o único que recebe `DB_MIGRATOR_*`, e cada serviço só sobe depois que seu container de migração termina (`capture-worker` depende do `capture` saudável). O `Makefile` faz a mesma tradução para `make dev`/`make migrate s=<serviço>`.

## 11. Política de migrations

- **Uma pasta `migrations/` e uma `version_table` por serviço**: `alembic_version_<serviço>`. Sem isso, dois serviços no mesmo banco disputariam a mesma `alembic_version`.
- **Histórico linear**: no máximo 1 head por serviço (os **6 serviços** com banco — `auth`, `notification`, `monitoring`, `payment`, `capture` e `storage` — têm exatamente 1 head linear cada, somando 36 revisões ativas). Se dois PRs criarem a mesma revisão, quem mergear por último rebaseia e renumera.
- Revisões sequenciais (`0001`, `0002`, …) em arquivos `YYYYMMDD_<rev>_<slug>.py`.
- **Uma revisão mergeada na `main` nunca é editada**; a mudança vem numa nova. A única exceção é o rebaseline do #3 (`users` → `auth`), aceito porque ainda não existe ambiente implantado e a troca de `version_table` já exige recriar o volume.
- **Migrations não importam models**: usam tipos físicos explícitos (`mysql.DATETIME(fsp=6)`, `mysql.CHAR(64, charset="ascii", collation="ascii_bin")`, `sa.text("CURRENT_TIMESTAMP(6)")`). Assim uma migration antiga continua igual mesmo que o model mude.
- **A tabela e o GRANT nascem juntos**, na mesma revisão. O usuário alvo vem do `DB_USER` do container de migração:
  ```python
  grant_table_privileges(
      op.get_bind(),
      table="users",
      privileges=["SELECT", "INSERT", "UPDATE"],
      user=context.config.attributes["runtime_db_user"],
  )
  ```
  O `downgrade` chama `revoke_table_privileges` **antes** do `DROP`, porque o MySQL não revoga privilégios de tabela apagada.
- Toda revisão tem `downgrade()` funcional. O CI (job `database`, criado no #3) roda `make db-test`, que num MySQL descartável com `docker/mysql/init` executa os testes marcados como `mysql` e, para cada serviço com `alembic.ini`:
  1. `alembic heads` (no máximo 1 linha);
  2. `upgrade head`;
  3. `alembic check`;
  4. `downgrade base`;
  5. `upgrade head`;
  6. confere que `alembic_version_<serviço>` existe no banco do serviço (pega um `VERSION_TABLE` copiado errado).
- As migrations rodam como `migrator`; os serviços nunca têm DDL.
- **Downgrade que pode falhar por dado:** o da `0009` do auth (#64) recria `uq_users_oab_uf_oab_number` e `uq_oab_registrations_oab_uf_oab_number_oab_kind`, e esses UNIQUE da `0008` valem para **qualquer status**. Antes de qualquer DDL ou UPDATE, o downgrade procura as duplicatas (mesma UF e número em `users`; mesma UF, número e categoria em `oab_registrations`, o que inclui a mesma suplementar informada por duas contas e a reivindicação já `rejected`). Se houver, ele falha com `RuntimeError` listando os ids e **não muda nada**: a versão continua `0009`, sem índice criado pela metade.
  - **Rejeitar a reivindicação não libera a volta**: a linha `rejected` continua colidindo. O que libera é **apagar a linha a mais**, e só o `migrator` apaga (o `auth_svc` não tem DELETE). Em `users`, a conta que fica sem a OAB precisa de outro número ou sair. Qual conta perde a inscrição é decisão do operador, não da migration.
  - Corrigido o dado, o downgrade roda de novo do zero. Testes: `test_downgrade_refuses_before_any_ddl_when_two_accounts_share_a_number`, `test_rejecting_the_duplicate_claim_does_not_unblock_the_downgrade` e `test_failed_downgrade_can_be_rerun_after_fixing_the_data` (`tests/mysql`).
  - O `make db-test` passa porque os testes limpam as tabelas do auth antes do `downgrade base`.

## 12. Plano de migrations da Sprint 1

| Serviço / `version_table` | Revisão | `down_revision` | Issue | Conteúdo |
|---|---|---|---|---|
| auth / `alembic_version_auth` | `0001` | — | #3 (rebaseline de `users`) | `users(id, email, name, created_at)` com os tipos finais + GRANT ao `auth_svc` |
| auth | `0002` | `0001` | #7 | `password_hash`, `status`, `email_verified_at`, `updated_at` + `ck_users_active_requires_verified` |
| auth | `0003` | `0002` | #8 | `email_verification_codes` + GRANT |
| auth | `0004` | `0003` | #9 | `refresh_tokens` + GRANT |
| notification / `alembic_version_notification` | `0001` | — | #6 | `notifications_sent` + GRANT ao `notification_svc` |
| monitoring / `alembic_version_monitoring` (banco `veriditi_logs`) | `0001` | — | #5 | `audit_events` + GRANT ao `veriditi_logs_writer` |

Se o #9 mergear antes do #8, os números das duas revisões trocam. As duas dependem só de `users`.

Já na Sprint 2 (base de produto e segurança):

| Serviço / `version_table` | Revisão | `down_revision` | Issue | Conteúdo |
|---|---|---|---|---|
| auth | `0005` | `0004` | #19 | `password_reset_tokens` + GRANT `SELECT, INSERT, UPDATE, DELETE`, e `password_reset` no fim do ENUM `refresh_tokens.revoke_reason` |
| auth | `0006` | `0005` | #60 | `user_type`, `cpf_enc`, `cpf_hmac` e as colunas da OAB em `users` (`oab_number`, `oab_uf`, `oab_kind`), com `uq_users_cpf_hmac`, `uq_users_oab_uf_oab_number` e `ck_users_oab_matches_type`; falha se `users` tiver linhas (dev: `make reset`) |
| auth | `0007` | `0006` | #18 | `user_mfa`, `mfa_recovery_codes` e `mfa_challenges` + GRANT `SELECT, INSERT, UPDATE` |
| auth | `0008` | `0007` | #64 | `oab_registrations` e `oab_situation_periods` + GRANT `SELECT, INSERT, UPDATE`; backfill da OAB de `users` (§5.13) |
| auth | `0009` | `0008` | #64 | reivindicação (D-U6): `verified_number`, `claim_user_id` e seus UNIQUE; sai `uq_oab_registrations_oab_uf_oab_number_oab_kind` e `uq_users_oab_uf_oab_number`; `transferred` no ENUM dos períodos. Downgrade recusa, sem DDL, se houver duplicata de qualquer status (§11) |
| payment / `alembic_version_payment` | `0001` | — | #21 | `credit_packages` + seed da D2 + GRANT `SELECT` ao `payment_svc` |
| payment | `0002` | `0001` | #22 | `orders` + GRANT `SELECT, INSERT, UPDATE` |
| payment | `0003` | `0002` | #73 | `credit_wallets` (`SELECT, INSERT, UPDATE`) e `credit_ledger` (`SELECT, INSERT`) |
| capture / `alembic_version_capture` | `0001` | — | #29 | `captures` + GRANT `SELECT, INSERT, UPDATE` ao `capture_svc` |
| capture | `0002` | `0001` | #30 | `device` (`desktop`/`mobile`) em `captures`, com DEFAULT `desktop` |
| capture | `0003` | `0002` | #31 | `duration_seconds` em `captures` (10 a 60 s, só no vídeo) com `ck_captures_duration_matches_type`; vídeos já gravados recebem `30` |
| storage / `alembic_version_storage` | `0001` | — | #27 | `evidences` e `evidence_files` + GRANT `SELECT, INSERT` ao `storage_svc` |
| storage | `0002` | `0001` | #28 | `title`, `url`, `started_at` e `finished_at` em `evidences` + `ix_evidences_user_id_created_at_id`; falha se `evidences` tiver linhas (dev: `make reset`) |
| monitoring | `0002` | `0001` | #34 | `prev_hash` e `hash` em `audit_events` (com o encadeamento dos eventos existentes), `audit_chain_head` + GRANT `SELECT, UPDATE` e os índices `(actor_id, id)` e `(resource_type, resource_id)` |

Organizações (ADR-026, ADR-027), webhooks/Checkout Pro (#23, #115), outbox transacional (#37) e captura interativa (#156):

| Serviço | Revisão | `down_revision` | Issue | Conteúdo |
|---|---|---|---|---|
| auth | `0010` | `0009` | #103 | `tenants`, `person_tenants`, `organizations`, `organization_memberships` + GRANTs (§7); `refresh_tokens.tenant_id` NULL + FK + índice; **backfill**: para cada `users.id`, `INSERT tenants (id = users.id, kind = 'person')` e `person_tenants (tenant_id = users.id, user_id = users.id)`; `refresh_tokens.tenant_id` = tenant pessoal; `tenants.AUTO_INCREMENT = 10^15` |
| auth | `0011` | `0010` | #104 | `membership_removed` no fim do ENUM `refresh_tokens.revoke_reason`; sem GRANT novo. O downgrade converte o motivo em `logout` |
| auth | `0012` | `0011` | #105 | contract: cria o tenant pessoal de quem tem token sem tenant, preenche `tenant_id = user_id` e torna `refresh_tokens.tenant_id` `NOT NULL`, sem DELETE nem DROP. O `ALTER` roda com `foreign_key_checks = 0` só na sessão da migration (o MySQL recusa o `MODIFY` de coluna com FK, erro 1832). Downgrade volta a aceitar NULL. Exige o código da #103 ou mais novo no ar, que já grava o tenant |
| auth | `0013` | `0012` | #37 | `auth_outbox` (`id`, `event_id` UQ, `stream`, `payload`, `created_at`, `published_at`, `attempts`; índice `ix_auth_outbox_published_at_id`) + GRANT `SELECT, INSERT, UPDATE, DELETE` ao `auth_svc` (`20261210_0013_auth_outbox.py`) |
| notification | `0002` | `0001` | #37 | `notification_outbox` + GRANT `SELECT, INSERT, UPDATE, DELETE` ao `notification_svc` (`20261210_0002_notification_outbox.py`) |
| payment | `0004` | `0003` | #107 | `orders`: remove `fk_orders_package_id_credit_packages` e `ix_orders_package_id`, adiciona `tenant_id` NULL → backfill `= user_id` → `NOT NULL`; `credit_wallets`: remove `fk_credit_ledger_user_id_credit_wallets` e `RENAME COLUMN user_id TO tenant_id`; `credit_ledger`: `tenant_id` NULL → backfill `= user_id` → `NOT NULL` e `RENAME COLUMN user_id TO actor_user_id`. Recusa downgrade se houver dado de organização |
| payment | `0005` | `0004` | #107 | troca PK, UNIQUE e índices em `orders` e `credit_ledger` (§5.15) e aplica `PARTITION BY HASH(tenant_id) PARTITIONS 8` (`tenant_partitioning.partition_clause`); `credit_wallets` não particiona. Downgrade recusa dado de organização e chama `REMOVE PARTITIONING` |
| payment | `0006` | `0005` | #23 | `payment_webhook_events` (`id`, `provider`, `provider_payment_id`, `received_at`, `processed_at`, `attempts`, `last_error`, `uq_payment_webhook_events_provider_provider_payment_id`, `ix_payment_webhook_events_processed_at_id`) + GRANT `SELECT, INSERT, UPDATE` ao `payment_svc`, sem DELETE (`20261210_0006_payment_webhook_events.py`) |
| payment | `0007` | `0006` | #115 | `orders.payment_method` (`VARCHAR(20)` ascii_bin, `NOT NULL DEFAULT 'pix'`) e `orders.checkout_url` (`VARCHAR(500)` NULL), Checkout Pro do Mercado Pago (ADR-029); sem GRANT novo (`20261210_0007_orders_payment_method_and_checkout_url.py`) |
| payment | `0008` | `0007` | #37 | `payment_outbox` + GRANT `SELECT, INSERT, UPDATE, DELETE` ao `payment_svc` (`20261210_0008_payment_outbox.py`) |
| capture | `0004` | `0003` | #109 | `captures`: `RENAME COLUMN user_id TO created_by_user_id`; `tenant_id` NULL → backfill `= created_by_user_id` → `NOT NULL`; troca de PK `(tenant_id, id)`, `ix_captures_id`, `uq_captures_tenant_id_idempotency_key`, `ix_captures_tenant_id_requested_at_id` (§5.15) e `PARTITION BY HASH(tenant_id) PARTITIONS 8` (#101). Recusa downgrade se houver dado de organização |
| capture | `0005` | `0004` | #37 | `capture_outbox` + GRANT `SELECT, INSERT, UPDATE, DELETE` ao `capture_svc` (`20261210_0005_capture_outbox.py`) |
| storage | `0003` | `0002` | #109 | `evidence_files`: remove `fk_evidence_files_evidence_id_evidences` e cria `ix_evidence_files_evidence_id`; `evidences`: `RENAME COLUMN user_id TO created_by_user_id`; `tenant_id` NULL → backfill `= created_by_user_id` → `NOT NULL`; troca de PK `(tenant_id, id)`, `ix_evidences_id`, `uq_evidences_tenant_id_capture_id`, `ix_evidences_tenant_id_created_at_id` (§5.15) e `PARTITION BY HASH(tenant_id) PARTITIONS 8` (#101). Recusa downgrade se houver dado de organização |
| storage | `0004` | `0003` | #37 | `storage_outbox` + GRANT `SELECT, INSERT, UPDATE, DELETE` ao `storage_svc` (`20261210_0004_storage_outbox.py`) |
| storage | `0005` | `0004` | #156 | `evidences.capture_source` (`ENUM('automatic','interactive') NOT NULL DEFAULT 'automatic'`), origem da mídia para captura interativa de aba (ADR-032; `20261210_0005_evidence_capture_source.py`) |
| monitoring | `0003` | `0002` | #110 | `audit_events.tenant_id` BIGINT NULL (`ALGORITHM=INSTANT`, sem default) + `ix_audit_events_tenant_id_occurred_at` e `ix_audit_events_tenant_id_id`; sem GRANT novo (o de tabela já cobre a coluna). O downgrade remove os índices e a coluna |

- **Mapeamento `user_id → tenant_id` (decisão de 2026-12-06, corrigida na r2 da #103):** o tenant pessoal tem `id = users.id` por **invariante** (`ck_person_tenants_tenant_id_is_user_id`), no backfill e em todo cadastro depois dele; as organizações ficam a partir de 10^15. Assim o payment preenche `tenant_id = user_id` para **qualquer** pedido pessoal, antes ou depois da `0010`, sem ler tabela do auth (§7) nem chamar HTTP numa migration. Dado novo usa o `X-Tenant-Id` do contexto (#106), nunca o `user_id`.
- **Alternativas rejeitadas:** `GET /internal/tenants/personal/{user_id}` na migration (depende de serviço no ar); `make reset` (aceitável sem produção, #17, mas perde os dados de dev).
- **Ordem de deploy:** a `0010` do auth antes de `payment 0004`, `capture 0004`, `storage 0003` e `monitoring 0003`. O compose já roda um `*-migrate` por serviço antes de cada serviço subir; o auth precisa ter migrado antes do `payment-migrate`, do `capture-migrate`, do `storage-migrate` e do `monitoring-migrate`. Com `EVENTS_TRANSPORT=outbox` (padrão), os 5 produtores exigem `REDIS_URL` para iniciar o relay em segundo plano.

## 13. Sprint 2: notas do modelo lógico

O DER da seção 3 é a referência. O DDL físico nasce em cada issue, que atualiza este documento no mesmo PR.

- **Outbox** (#37, [ADR-031](adr/0031-outbox-e-redis-streams.md)): uma tabela idêntica por serviço produtor (`auth_outbox`, `notification_outbox`, `payment_outbox`, `capture_outbox` e `storage_outbox` — definidas via `veriditi_common.outbox.outbox_table` e `veriditi_common.migrations.create_outbox_table`; o `monitoring` é apenas consumidor). No `payment`, os eventos financeiros usam a **mesma transação** do crédito/débito (`UnitOfWork.outbox`); nos demais casos, uma transação curta grava o evento. O relay do produtor (`OutboxRelay`, lote de 100, `FOR UPDATE SKIP LOCKED`) publica no Redis Streams (`events.audit` e `events.notifications`) e apaga linhas publicadas há mais de 7 dias em lotes de 1000.
  ```sql
  -- Exemplo para <serviço>_outbox (auth, notification, payment, capture, storage)
  CREATE TABLE <serviço>_outbox (
    id           BIGINT      NOT NULL AUTO_INCREMENT,
    event_id     CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    stream       VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
    payload      JSON        NOT NULL,
    created_at   DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    published_at DATETIME(6) NULL,
    attempts     INT         NOT NULL DEFAULT 0,
    CONSTRAINT pk_<serviço>_outbox PRIMARY KEY (id),
    CONSTRAINT uq_<serviço>_outbox_event_id UNIQUE (event_id),
    INDEX ix_<serviço>_outbox_published_at_id (published_at, id)
  );
  ```
  - GRANTs de cada `<serviço>_outbox`: `SELECT, INSERT, UPDATE, DELETE` apenas para o usuário de runtime do próprio serviço (`auth_svc`, `notification_svc`, `payment_svc`, `capture_svc`, `storage_svc`).
- **Consumidores idempotentes**: `audit_events.event_id` e `notifications_sent.idempotency_key` já cumprem esse papel no consumo de `events.audit` e `events.notifications` (`XREADGROUP`, `XAUTOCLAIM` após 60 s e envio para `<stream>.dlq` após 5 entregas).
- **Créditos**: `credit_wallets.balance` tem `CHECK (balance >= 0)`. O débito é condicional (`UPDATE credit_wallets SET balance = balance - :n WHERE tenant_id = :t AND balance >= :n`, desde a #107) e cada movimento gera uma linha em `credit_ledger`, com `balance_after`.
- **Provas**: entraram no #27 (§5.10), evoluíram para multi-tenant na `0003` (#109) e ganharam `capture_source` na `0005` (#156, ADR-032).

## 14. Divergências com as issues

Conferido originalmente em 2026-11-12 e atualizado até 2026-12-10 (commit `b8f1700`). Vale o que está neste documento.

| Issue | O que diz | Decisão | Justificativa |
|---|---|---|---|
| #7, #8, #9 | `DATETIME` / `CURRENT_TIMESTAMP` | `DATETIME(6)` + `CURRENT_TIMESTAMP(6)`, em UTC | Convenção do #41. O MySQL exige o mesmo fsp no tipo e no default |
| #7 | `updated_at … ON UPDATE CURRENT_TIMESTAMP` | Mantido com fsp 6 no DDL do MySQL, mais `onupdate=utcnow` no model | O SQLite dos testes não tem `ON UPDATE` |
| #5 | Índices `ix_actor_time` e `ix_action_time` | `ix_audit_events_actor_id_occurred_at`, `ix_audit_events_action_occurred_at` | `naming_convention` |
| #5 | `audit_events` sem `prev_hash`/`hash`; o #41 os tem no DER | Entraram na migration `0002` do #34 | O #5 adiou o encadeamento para o #34 |
| #29 | `capture_prices` no payment (DER do #41) | Preço por tipo na configuração do capture e gravado em `captures.credits_charged` | Nenhum requisito define o preço nem a mudança dele; uma tabela entra quando houver tela de administração. O estorno usa o valor gravado |
| #29 | Auditoria `capture.requested`, `capture.started`… | `capture.capture.requested`, `.started`, `.completed` e `.failed` | O `AuditEvent` exige `<serviço>.<entidade>.<verbo>` |
| #29 | DDL sem `title`, sem `idempotency_key` e com `requested_at` como `ix_user_time` | `title` obrigatório (REQ08), `UNIQUE (user_id, idempotency_key)`, `manifest_sha256` e índice `(user_id, requested_at, id)` | Alinhamento da #70 e pedido idempotente, como em `orders` |
| #30 | Imagem do worker em `mcr.microsoft.com/playwright/python` | Estágio `worker` do Dockerfile do capture sobre `python:3.12-slim`, com `playwright install --with-deps --only-shell chromium` | O navegador instalado é sempre o da versão do pacote no `uv.lock`, sem casar a tag da imagem com a biblioteca |
| #30 | "data/hora UTC (NTP do servidor)" e "IP de saída" | Relógio do worker (`clock: utc-ntp` no manifest) e `CAPTURE_EGRESS_IP` ou o IP da interface | O host sincroniza por NTP; o IP público atrás de NAT só a configuração conhece |
| #28 | REQ12/REQ13: título, status e "usuário responsável" na listagem e no detalhe | `title`, `url`, `started_at` e `finished_at` copiados do manifest para `evidences`; o status de uma prova é sempre concluída, e as capturas em andamento ou com falha vêm do capture (#29). O responsável é o e-mail da sessão (só o dono vê a prova) | Listar sem abrir o bucket; o storage não lê tabela do capture nem do auth (§7) |
| #28 | `POST /api/verify` "recebe um arquivo (até 200 MB)" | JSON com o hash ou o arquivo em `application/octet-stream`; o limite de 200 MB vale só nessa rota do gateway | A web calcula o hash no navegador e não envia o arquivo (privacidade); o octet-stream evita o parser multipart para um único arquivo |
| #28 | REQ15: o relatório do registro no `.zip` | Entregue pela #117 (RF27): `GET /api/evidences/{id}/report` (só o autor no tenant ativo) e `relatorio.pdf` + `relatorio.pdf.sha256` incluídos no `.zip` (`/package`) | No `.zip`, o PDF leva os dados do autor quando baixado por ele e omite dados pessoais para outros membros da organização; `storage` consulta o perfil no `auth` sob demanda sem replicar PII |
| #34 | "Inserção serializada (lock de aplicação/`SELECT ... FOR UPDATE` no último evento)" | `FOR UPDATE` na linha única de `audit_chain_head`, que o writer pode atualizar | Travar o último evento deixa duas transações encadearem no mesmo hash; a cabeça também denuncia o fim cortado |
| #34 | "Job diário" | `make audit-anchor` agendado no cron, como o backup | Sem scheduler no stack; o job sai com 1 quando a cadeia quebra |
| #34 | `GET /api/evidences/{id}/audit` e a linha do tempo no `.zip` | Ficam na #28 | Quem é dono da prova é o storage; o monitoring já filtra por `resource_type`/`resource_id` |
| #5 | `services/ingest_event.py` | `use_cases/ingest_event.py` e `use_cases/list_events.py`, atrás de `ports.AuditEventRepository` | Padrão do projeto: `ports.py` + `adapters/` + `use_cases/` + `dependencies.py` |
| #5 | Filtrar `password`, `token`, `code` e `secret` do `metadata` | `redact` da lib (`is_sensitive_key`, superconjunto desses nomes): o valor vira `[redacted]` e a chave fica | A mesma regra dos logs; a chave preservada mostra o bug no produtor |
| #5 | O endpoint "recebe um `AuditEvent`" | `AuditEventIn(AuditEvent)` com `event_id`, `occurred_at` e `request_id` obrigatórios (`request_id` aceita `null` explícito) | Os defaults do produtor gerariam um `event_id` novo a cada reenvio, usariam o relógio do monitoring e herdariam o `X-Request-ID` do próprio POST |
| #5 | `received_at DEFAULT CURRENT_TIMESTAMP(6)` | DEFAULT mantido, mas o caso de uso grava o relógio injetado | Testável; o DEFAULT cobre INSERT manual |
| #5 | "Paginado por cursor `id`" | `after_id` exclusivo, `id` crescente, `limit` 50 (máx. 200, fora disso 422) e `next_cursor` | Paginação estável dos eventos já confirmados. Não acompanha a cauda com escritas concorrentes (§5.5 e §15) |
| #5 | `occurred_at BETWEEN :from AND :to` | `occurred_at >= :from AND occurred_at < :to`; `from > to` dá 422 no formato de validação, com `type` `invalid_time_range` em `["query","from"]` | Janelas vizinhas não contam o mesmo evento duas vezes |
| #5 | `metadata JSON NULL` sem regra | `{}` vira NULL de SQL (`JSON(none_as_null=True)`) e NULL volta como `{}` | Sem `none_as_null`, o SQLAlchemy gravaria o JSON `null` |
| #5 | Corpo do 202 não definido | `{"status":"accepted"}`, igual para evento novo e reenvio, só depois do COMMIT | O produtor trata o 202 como "gravado"; falha no banco é 500 e cai no fallback |
| #6 | `notifications_sent(idempotency_key PK, template, sent_at)` | `id` PK + `uq_notifications_sent_idempotency_key`, mais `status`, `attempts` e `message_id` | Mesma garantia de deduplicação. A PK curta e sequencial evita *page splits* no índice clusterizado, e os índices secundários não carregam uma chave de 128 bytes. O status distingue entregue, falha e em andamento, e deixa detectar o `pending` órfão (§5.4) |
| #6 | "repetida em até 24 h não reenvia" | A deduplicação é permanente até a limpeza (#35/#37) | Mais forte que o pedido e sem consulta por janela |
| #6 | Envio em `BackgroundTasks` | Fila `defer` do `RequestContextMiddleware`, atrás da porta `Scheduler` | As `BackgroundTasks` se perdem numa resposta de erro; a fila mantém o `request_id`, e o evento de auditoria herda o `X-Request-ID` do produtor |
| #6 | "até 3 tentativas com backoff (1 s, 2 s, 4 s)" | No máximo 3 envios, com esperas de 1 s e 2 s; 5xx encerra na hora | O §5.4 e o RF11 dizem 3 tentativas, e o 4 s só existiria numa 4ª. Trocar é mudar o `RetryPolicy.delays` para `(1.0, 2.0, 4.0)` |
| #6 | `message_id` "devolvido pelo SMTP" (este documento) | Gerado pelo notification (`make_msgid`), igual em todas as tentativas, gravado só em `sent` | O aiosmtplib não devolve o id; o Message-ID repetido deixa o MTA deduplicar uma entrega dupla |
| #6 | Status `failed` sem regra | `failed` é terminal para a mesma chave: a chave repetida não reenvia | Recuperação pelo reenvio do código no auth (chave nova); a entrega #37 adicionou `*_outbox` e `events.notifications` antes da reserva em `notifications_sent` |
| #6 | Sucesso registra "só template, destinatário mascarado e `message_id`" | Mais `attempts` e `idempotency_key` no `metadata`; `resource_id` = `notifications_sent.id` | Nenhum dos dois é conteúdo nem PII; a chave (até 128) não cabe no `resource_id` (até 64) |
| #6 | "422 com a lista de templates válidos" | Formato de validação do FastAPI: `type` `unknown_template` em `["body","template"]`, com a lista ordenada no `msg` | Um único formato de 422 por endpoint, como o `invalid_time_range` do #5 |
| #6 | Link de boas-vindas não definido | `{WEB_URL}/entrar`; a verificação aponta para `{WEB_URL}/verificar-email` | Rotas existentes em `apps/web/src/app/(public)` |
| #8 | Sem `purpose`; `TINYINT` | `purpose ENUM('email_verification','mfa')` (DER do #41) | O MFA por e-mail (#18) reaproveita a tabela |
| #8, #9 | `REFERENCES users(id)` sem regra | FK nomeada com `RESTRICT` | Usuário nunca é apagado |
| #9 | Sem motivo da revogação | `revoke_reason` + CHECK de consistência | Distingue rotação, logout e roubo na auditoria |
| #9 | `family_id` sem índice; o harness sugeria um | Sem índice na Sprint 1 | O reuso revoga por usuário; nenhuma consulta usa `family_id` |
| #19 | `token_hash CHAR(64)`, `DATETIME`, `used_at`, FK sem regra, `requested_ip` sem tipo de charset | `CHAR(64)` ascii_bin (`HashHex`), `DATETIME(6)` UTC, `consumed_at`, FK `RESTRICT` nomeada, índice `(user_id, consumed_at)` | Convenções do #41. `consumed_at` cobre o token usado **e** o substituído, como em `email_verification_codes`; o índice atende a invalidação dos anteriores |
| #19 | Revogar todas as sessões, sem motivo | `revoke_reason = 'password_reset'` (fim do ENUM) | Distingue o reset de logout e de roubo na trilha de sessões |
| #19 | "O MFA continua exigido no próximo login" | O reset não toca em `user_mfa`; o login seguinte continua desafiado pelo #18 | O desafio depende só de `user_mfa.enabled_at`, que o reset não muda |
| #19 | Auditoria só com os nomes das ações | `reset_requested` também com `outcome=failure` (conta inexistente ou não ativa) e `reset_failed` com `metadata.reason` (`malformed`, `not_found`, `expired`, `consumed`, `account_not_active`) | A resposta é a mesma para todos os casos; a trilha guarda o motivo, nunca o e-mail nem o token |
| #60 | "CPF guardado cifrado" | `cpf_enc` (AES-256-GCM com byte de versão e AAD fixo) + `cpf_hmac` (HMAC-SHA256 com chave separada) | Cifra com nonce aleatório não serve de UNIQUE e hash sem chave é revertido por força bruta (ADR-024) |
| #60 | OAB sem modelo físico | Colunas nulas em `users`, CHECK por tipo e UNIQUE `(oab_uf, oab_number)` | Uma inscrição por advogado nesta entrega. O #64 trouxe a tabela de várias inscrições, o status de verificação e retirou o UNIQUE (D-U6) |
| #64 | "Consultar o CNA" | Conferência manual por operador, pela CLI do auth, sem scraping nem API de terceiro | Não há API oficial e o Provimento 95/2000 veda fornecer o cadastro a terceiros (ADR-030) |
| #64 | Categorias `principal, suplementar, transitoria, estagiario` | Entrada só de `principal` (cadastro) e `suplementar` (perfil); as outras ficam no ENUM | "Transitória" não tem base legal encontrada; estagiário não é advogado (D-U8a) |
| #100/#103 | §12 antigo: `tenants.id = users.id` só no backfill, com o AUTO_INCREMENT seguindo | r2: o tenant pessoal tem `id = users.id` sempre (CHECK) e as organizações começam em 10^15 | Depois da `0009` os ids divergiam, e `tenant_id = user_id` na #107 mandaria pedidos para o tenant de outro usuário (D1 do QA da #103) |
| #60 | Usuários existentes sem CPF | A `0006` falha com mensagem se `users` não estiver vazia | Sem ambiente implantado (#17); em dev, `make reset` |
| #18 | DDL com `user_mfa` e `mfa_recovery_codes` | Mais `mfa_challenges`, `created_at`/`updated_at`, `DATETIME(6)` UTC, hash em `CHAR(64)` ascii_bin, FKs nomeadas e `UNIQUE (user_id, code_hash)` | "5 falhas ⇒ `mfa_token` invalidado" precisa de estado: um JWT não é revogável. O desafio também torna o token de uso único |
| #18 | `methods: ["totp","email"]` | `["totp", "email", "recovery_code"]` | O código de recuperação também é um método do `mfa/verify` (`RecoveryCodeFactor`) |
| #18 | "O primeiro login exige configurar MFA" | Ligado por `MFA_ENFORCED` (padrão `true`); a #20 acrescenta `POST /me/mfa/totp/setup` e `/confirm` para sessões abertas sem MFA | Sessões de antes do MFA (ou com `MFA_ENFORCED=false`) também precisam configurar, e não têm `mfa_token` de setup |
| #27 | `evidences` com `object_key`, `sha256`, `size_bytes`, `content_type` e `version_id` | Esses campos ficam em `evidence_files`, uma linha por arquivo (o manifest incluído); `evidences` guarda o `manifest_sha256` e a retenção. `content_type` entrou no DER | Uma prova tem vários arquivos (DER do #41); com o manifest como linha, um só índice atende a verificação por hash de arquivo e de prova |
| #27 | `X-Content-SHA256` divergente: "objeto descartado" | Os arquivos só são concluídos (`CompleteMultipartUpload`) depois de todos os hashes conferidos; a divergência aborta os envios | Com Object Lock COMPLIANCE e a policy sem `DeleteObject`, objeto gravado não pode ser apagado |
| #27 | `X-Content-SHA256` como header da requisição | Header de cada parte do multipart | Uma requisição leva vários arquivos, cada um com o seu hash |
| #3, #5 | `LOGS_DB_MIGRATOR_*` separado | Um único `migrator` para os dois bancos | Uma credencial de DDL a menos para gerenciar; o runtime continua separado |
| #3 | `LogsDbSettings` / `env_prefix="LOGS_DB_"` para o monitoring | O monitoring usa o `ServiceSettings` com `db_name = "veriditi_logs"` como padrão; o compose mapeia `LOGS_DB_PASSWORD` para `DB_PASSWORD` | Um único `migrator` (acima); nome do banco e do usuário são fixos pelo init, então só a senha vai para o `.env` |
| #3 | Compose sobe 9 serviços, sem `notification-migrate` | Entra o `notification-migrate` | O notification é dono de `notifications_sent` (seções 7 e 12) e a seção 10 exige `<serviço>-migrate` antes do serviço; até o #6, com `versions/` vazia, ele só criava a `alembic_version_notification` |
| #3 | Healthcheck em `/health/ready` checa o banco | Os três serviços com banco checam: o `auth` desde o #3, o `monitoring` desde o #5 e o `notification` desde o #6, que cria a tabela dele | Antes do #6, sem nenhum GRANT, o `notification_svc` nem conectava (1044, seção 10), e o compose ficaria `unhealthy` |
| #3 | Job `database`: `alembic heads` com 1 linha | No máximo 1 linha (0 enquanto o serviço não tem revisão) | Notification e monitoring nascem sem revisão; com qualquer revisão, a regra de 1 head continua (seção 11) |
| #3 | `01-logs-db.sql` cria o usuário `veriditi_logs_writer` | O usuário é criado em `02-service-users.sh` | A senha vem do ambiente, e `.sql` não expande `${VAR}` |
| #41 (exemplo) | `02-service-users.sql` com `${AUTH_DB_PASSWORD}` e GRANT no init | `.sh` + GRANT na migration | Mesmo motivo; GRANT de SELECT/INSERT exige tabela existente |
| #41 (exemplo) | `auth_svc` com DELETE em `users` | Sem DELETE em `users` | Convenção de exclusão do próprio #41 (`blocked` + anonimização) |
| #41 (critério) | "o payment não consegue ler `refresh_tokens`" | Provado com `notification_svc` até o `payment_svc` existir (#21) | O usuário do payment só nasce na Sprint 2 |
| #2 | ADRs 001–019 já reservadas | Novas ADRs: 020–023 | Evita colisão de numeração |
| #100 | `organizations(kind personal\|organization)` + vínculo `admin` pessoal | Supertipo `tenants` + `person_tenants`/`organizations` (§5.14) | PJ com CNPJ sem colunas nulas por tipo; o CPF fica só em `users` (ADR-024); `tenant_id` único por linha. Decisão do usuário de 2026-12-06 |
| #100 | `credit_wallets(tenant_id PK)`, `credit_ledger(tenant_id, …)` sem PK definida | PK `(tenant_id, id)` + índice em `id` (§5.15) | Exigência do particionamento (#101) |
| #100 | `evidence_files` sem tenant | Sem `tenant_id` e não particionada: herda pelo `evidence_id`, sem FK (§5.15) | Decidido na #101: `evidences` é particionada, então a FK sai (1506); `evidence_files` não tem consulta por tenant |
| #103 | "tenant pessoal `kind='personal'` e um vínculo `admin`" | `tenants.kind = 'person'` + `person_tenants`; o dono é `admin` implícito | Mesmo motivo da primeira linha #100. O `409 personal_organization` da #104 continua: tenant `person` não aceita membro |
| #100 | Mapeamento por `GET /internal/tenants/personal/{user_id}` | `tenants.id = users.id` no backfill (§12) | Sem leitura entre serviços numa migration |
| #104 | "ler os vínculos com `SELECT … FOR UPDATE` filtrado por `organization_id`" | Antes dos vínculos, `FOR UPDATE` na linha de `organizations` (§5.14) | Um lock de registro único serializa a organização e evita deadlock por gap lock entre operações da mesma organização |
| #98, #100, #102, #108, #109, #112, #113, #114 | Papel `viewer` | Só `admin` e `member` (ENUM de dois valores) | Decisão do usuário de 2026-12-06 (ADR-026 literal) |
| #37, #40 | "ADR-020" para Redis Streams e colunas `event_type` / `occurred_at` na outbox | [ADR-031](adr/0031-outbox-e-redis-streams.md); `<serviço>_outbox` usa `stream` e `created_at` (§13) | A ADR-020 já pertencia ao #41; `stream` indica o stream de destino (`events.audit` ou `events.notifications`) |
| #115 | Checkout Pro sem persistir método no pedido | `orders.payment_method` e `orders.checkout_url` (`payment 0007`, [ADR-029](adr/0029-dois-caminhos-de-pagamento-req06.md)) | Permite distinguir PIX na plataforma e Checkout Pro na checagem de idempotência e manter o link de redirecionamento enquanto `pending` |
| #156 | Captura interativa sem persistência própria em `captures` | `evidences.capture_source` (`storage 0005`, [ADR-032](adr/0032-captura-interativa.md)); a captura interativa debita e grava direto no `storage` sem linha em `captures` | A mídia é produzida na aba do navegador e enviada em seguida; não há job assíncrono em fila nem tabela extra |
| #35 | `operational_logs` e bucket `log-archive` | Não implementados nesta entrega (~90% do escopo) | Ficou no backlog após entrega do encadeamento (#34), multi-tenancy (#110) e outbox (#37) |

## 15. Riscos e perguntas em aberto

- **Estorno no provedor (#23):** quando o Mercado Pago devolve um PIX de pedido já pago (`refunded`), o sistema só audita (`payment.order.refunded_by_provider`) e registra `log.error`; **não** debita os créditos já concedidos. O operador decide caso a caso. Estorno automático de crédito exigiria definir o que fazer com crédito já gasto (saldo negativo) e fica fora do escopo.

- **Volume de desenvolvimento**: os scripts de init só rodam com o volume vazio. Todo mundo precisa de `docker compose down -v` no #3 (troca de usuários e rebaseline).
- **`utf8mb4_0900_ai_ci` em `users.email`**: o UNIQUE ignora caixa (desejável) e acentos (`joão@` = `joao@`). E-mails com acento são raros. **Pergunta ao time**: vale usar `utf8mb4_0900_as_cs` só nessa coluna?
- **`migrator` com `GRANT OPTION`** nos dois bancos é a credencial mais sensível depois do root. Em produção, ela deve ficar só no job de migração.
- **`ENUM` nativo**: adicionar valor no fim é um `ALTER` instantâneo; remover ou reordenar exige migration cuidadosa.
- **Retenção, `operational_logs` e LGPD (#35)** de `actor_ip`, `created_ip` e `user_agent`: módulo de limpeza e retenção de logs operacionais (`operational_logs`, bucket `log-archive` e expurgo de `notifications_sent`) **não implementado nesta entrega**; prazos de retenção LGPD seguem pendentes de definição com o time.
- **Cursor por `id` e escritas concorrentes**: o `AUTO_INCREMENT` é reservado no INSERT e fica visível só no COMMIT, fora de ordem. Ler a cauda por `after_id` pode pular eventos confirmados depois. Por isso o encadeamento do #34 usa a cabeça travada em `audit_chain_head` (`FOR UPDATE`), e qualquer leitura incremental futura precisaria de marca d'água atrasada (`received_at < now() - Δ`) ou sequência sob lock (§5.5).
- **`pending` órfão em `notifications_sent`**: com `POST /internal/notifications` (ou `EVENTS_TRANSPORT=http`), uma queda entre a reserva e o fim do envio bloqueia a chave para sempre (§5.4). Mitigado pelo `stop_grace_period`, pelo reenvio do código no auth, pela consulta de detecção e pela entrega do #37 (o consumidor em `events.notifications` tenta o SMTP antes do `XACK`, evitando perda antes da reserva).
- **Entrega duplicada de e-mail**: se o MTA aceitou o `DATA` e a conexão caiu antes do `250`, o retry reenvia. O Message-ID igual em todas as tentativas deixa o MTA ou o cliente deduplicar. "No máximo uma vez por chave" vale para POSTs repetidos; o SMTP fica em "pelo menos uma vez" dentro das 3 tentativas.
- **Auditoria e e-mails** saem pela outbox e pelo Redis Streams (ADR-031): sobrevivem à queda do monitoring, do notification e do Redis. Com `EVENTS_TRANSPORT=http` volta o HTTP *fire-and-forget* da ADR-016, em que um evento pode se perder. O payload dos e-mails fica em repouso na outbox (7 dias) e no stream.
- **Revisão do domínio jurídico e dos tenants** (DDL do diagrama testado no MySQL 8.4 do `make db-test`). O banco **não** garante, e ficam no código ou seguem pendentes:
  - **OAB reivindicada por terceiro:** **resolvido no #64** (`0009`): a unicidade vale só para `verified`, e o número de outra conta entra como reivindicação pendente para o operador (§5.13).
  - **Suspensão e reativação:** **resolvido no #64**: a revisão do operador fecha e abre períodos em `oab_situation_periods` (com `suspended`, `licensed`, `cancelled` e `transferred`), sem DELETE, com a inscrição travada por `FOR UPDATE`.
  - **Prova × OAB no momento da captura:** o #64 grava `inscribed_at` e os períodos; o snapshot `author_oab_*` em `CAPTURES` **ficou fora da #109** e não foi implementado nesta entrega (exigiria o capture consultar o auth a cada pedido); segue pendente no backlog.
  - **Advogado sem OAB:** o banco não impede `common` com inscrição, `suplementar` sem `principal`, ou `lawyer` sem inscrição ativa. O #64 garante no código (`domain/oab.py`, com testes); `lawyer` sem inscrição continua sem garantia do banco até o *contract* (D-U7).
  - **Reconferência no CNA:** a situação no CNA muda sem aviso; a nossa só muda numa nova revisão do operador (ADR-030).
  - **Organização sem admin:** o banco não impede remover ou rebaixar o último `admin`. **Resolvido no #104:** invariante no caso de uso, com `FOR UPDATE` na organização e nos vínculos (§5.14) e testes `mysql` de remoções, saídas e rebaixamentos concorrentes. Admin com a conta `blocked` **conta** como admin (decisão do usuário): a organização pode ficar sem admin ativo, e o desbloqueio ou a transferência é do operador.
  - **Enumeração de e-mail (#104):** o admin de qualquer organização descobre se um e-mail tem conta verificada (`404 user_not_found` contra `201`/`409`). Aceito pela issue. **Mitigação aplicada (#106):** o gateway limita a escrita em `/api/organizations*` a 30 por IP por minuto, e as tentativas são auditadas. É parcial: o limite é por IP, não por conta, e quem distribui os pedidos entre IPs o contorna.
  - **CNPJ ocupado (#104):** o CNPJ é declarado (formato, dígito e unicidade), sem conferência automática na Receita Federal nesta entrega. Quem cadastrar o CNPJ de outro escritório faz o dono receber `409 cnpj_already_registered`; a disputa é resolvida manualmente pelo operador.
  - **Sem paginação nem limite (#104):** `GET /organizations` e a lista de membros não paginam, e não há limite de organizações por usuário (decisão do usuário). A #106 limita a escrita (inclui a criação) a 30 por IP por minuto no gateway; as listagens seguem sem limite.
  - **Troca de contexto exige o refresh token (#105, R1):** `POST /auth/context` aceita só `{organization_id, refresh_token}` (`extra="forbid"`) e confere que o token é da pessoa, da família do `sid`, está vivo e no prazo (qualquer falha: o mesmo `401`, sem rotacionar nem contar como reuso). Sem isso, quem tivesse apenas um access token vazado o renovaria por 900 s a cada chamada, enquanto a sessão durasse (medido pelo QA: 6 trocas a cada 850 s estenderam o `exp` em 6000 s). A web (#111, implementada) envia o `refresh_token` a partir do cookie httpOnly `vrd_refresh` (só o servidor da web o lê) e atualiza apenas o `vrd_access`. Efeito colateral: o refresh e a troca não devem rodar ao mesmo tempo no mesmo cliente, porque a troca com o token que o refresh acabou de rotacionar dá `401`; a web serializa as duas chamadas. **Ressalva ao sair da organização ativa (#151):** `POST /api/organizations/{id}/leave` revoga todas as sessões do usuário naquela organização (`membership_removed`); se a organização era o contexto ativo, a tentativa subsequente da web de voltar ao contexto pessoal pode falhar e exigir novo login (`/sessao/expirada`).
  - **Defasagem do access token (#104, #105):** o access token já emitido vale até expirar (900 s). Quem foi removido, ou teve o papel trocado, continua agindo com o `tid`/`trole` antigos até lá; o refresh seguinte dá `401` (removido) ou traz o papel novo. O mesmo vale para o token anterior a uma troca de contexto. Revogação imediata (lista de `jti`) está fora do escopo; **risco aceito**.
  - **Revogação × fallback ao pessoal (#104 → #105):** **decidido no #105** (usuário): o refresh de quem foi removido falha com `401` (token revogado `membership_removed`) e não volta à conta pessoal. A pessoa entra de novo, e as sessões dela em outros tenants seguem valendo.
  - **Remoção durante um refresh (#104 → #105):** **resolvido no #105:** o refresh trava o vínculo (`FOR SHARE`) até o COMMIT, e uma rotação sem efeito relê o `revoke_reason` em vez de presumir reuso (§5.14). Testes em `tests/mysql/test_s2_104_qa_mysql.py` e `test_s2_105_context_mysql.py`.
  - **Gap lock entre organizações vizinhas (#104):** travar os vínculos da organização N+1 faz o `INSERT` de membro na N esperar, e adições concorrentes em vizinhas podem dar deadlock (1213). O retry absorveu todos no teste de carga, sem 503. Rever se o log `transaction_retried` ficar frequente.
  - **Caractere inválido no nome (#104):** um surrogate solto em `legal_name` ou `trade_name` responde 500 em vez de 422, como o `PATCH /me` já faz. O log não leva o nome.
  - **Partição × organização nova (#104):** a criação não chama rotina de partição; o esquema `HASH(tenant_id) PARTITIONS 8` (#101) não precisa criar partições por organização.
  - **Sessão fora do tenant:** `refresh_tokens.tenant_id` só tem FK para `tenants`. **Resolvido no #105** (decisão do #100): o refresh e a troca de contexto conferem o vínculo travado, e remover um membro revoga as sessões dele no tenant (`ix_refresh_tokens_tenant_id_user_id`, §5.14). Um `tenant_members` único com FK composta `(user_id, tenant_id)` foi rejeitado: bloquearia remover o membro enquanto houvesse token não expurgado.
  - **Tenant sem subtipo:** `tenants` sem linha em `person_tenants` ou `organizations` é aceito; o subtipo único é garantido no caso de uso (mesma transação). Na #103 o cadastro cria o tenant pessoal com o subtipo na mesma transação, com teste de atomicidade; a organização segue a mesma regra desde a #104. O formato do CNPJ tem `ck_organizations_cnpj_format` (o MySQL 8.4 aceita `REGEXP_LIKE` em CHECK, §5.14); o dígito verificador fica no código. `organizations` segue sem coluna `status` nem verificação automática do CNPJ nesta entrega.
  - **Limite de ids de usuário (r2 da #103):** `users.id` não pode chegar a 10^15. O `ck_person_tenants_personal_range` faz o cadastro falhar antes de invadir a faixa das organizações. No SQLite dos testes não há CHECK de faixa nem `AUTO_INCREMENT = 10^15`: a fixture insere um tenant sentinela `id = 10^15 - 1` (`add_org_tenant_sentinel` no `conftest.py`).
  - **Partição (decidida na #101 e aplicada nas #107/#109):** `HASH(tenant_id) PARTITIONS 8` agrupa tenants (o 1 e o 9 dividem a mesma), então a "partição exclusiva por organização" ou banco dedicado para órgãos públicos da ADR-027 **não ocorre** e a exigência 3 do cliente segue atendida apenas parcialmente (ADR-027, Limitações Conhecidas). A rotina por organização **não se aplica** ao esquema (§5.15). `provider_payment_id` só é único **dentro do tenant**; o webhook sem `external_reference` varre as 8 partições via `ix_orders_provider_payment_id` (#108). O mesmo vale para busca por `id` UUID sem tenant (`INDEX (id)` comum: uma sonda por partição) e para achar a prova pelo hash público (`evidence_files` não é particionada: uma sonda). O particionamento e a remoção de FKs com testes de reconciliação já estão aplicados em `payment 0004`/`0005`, `capture 0004` e `storage 0003`. Mudar N depois copia a tabela inteira. Ver a [ADR-027, Detalhamento](adr/0027-adicao-organizacoes-banco-de-dados.md#detalhamento-esquema-de-partição-101).
  - **Papéis e autoria:** só `admin` e `member` (ADR-026, decisão de 2026-12-06; ENUM de dois valores na §5.14). Quem não é membro aparece como `created_by_user_id` sem erro no banco: o papel e o vínculo são conferidos no código (#102, #109).
  - **Faturamento da PJ:** `orders` só guarda `billing_cpf_masked` (14 caracteres, máscara de CPF). A compra de uma organização precisa do CNPJ e da razão social no documento fiscal — **segue pendente** nesta entrega.
- **Pagamento por tenant (#107, #108):**
  - **Rollout da `payment 0004`:** o DDL do MySQL não é transacional. Um pod antigo que grave um pedido ou um movimento entre o backfill e o `NOT NULL` deixa `tenant_id` nulo, e o `MODIFY` falha, parando o CD. Com o tráfego atual a janela é de segundos; em produção, parar os pods do payment (ou o tráfego de compra) antes de migrar.
  - **Cópia da tabela na `0005`:** o `ALTER` com o `PARTITION BY` copia `orders` e `credit_ledger` e bloqueia escrita (1,4 s para 200 mil linhas no spike).
  - **Integridade sem FK:** `credit_ledger → credit_wallets` e `orders → credit_packages` viraram referência lógica. O débito e o crédito gravam carteira e movimento na mesma transação, e um teste de reconciliação confere a soma do ledger contra o saldo.
  - **Downgrade:** a `0004` e a `0005` recusam descer se houver dado de organização, porque o esquema antigo (por `user_id`) não o representa; apague ou migre esses dados antes.
  - **Quem vê o quê:** `member` consulta saldo e extrato (`credits:view`); compra, detalhe e confirmação de pedido exigem `credits:purchase` (só `admin`), porque o pedido traz os dados de faturamento.
  - **Faturamento da PJ:** continua só com CPF mascarado; o CNPJ e a razão social no documento fiscal seguem pendentes.
  - **Sem cliente e processo:** não há entidade para o cliente do advogado nem para o número do processo (CNJ), e toda prova do tenant fica visível a todos os membros, mesmo com o sigilo profissional entre clientes de um escritório. Decisão de produto: vale uma `matters` por tenant, com visibilidade por prova?
- **Provas por tenant (#109):**
  - **Dono e autor:** `captures` e `evidences` têm `tenant_id` (de quem é) e `created_by_user_id` (quem pediu, antes `user_id`). Todos os membros listam e abrem as provas do tenant ativo (`evidence:view`); prova de outro tenant dá `404` em todas as rotas, inclusive para a própria autora fora daquele contexto.
  - **Bucket:** prova nova vai para `tenants/<tenant_id>/<capture_id>/…`. As antigas ficam em `<user_id>/…` (o Object Lock não deixa mover) e continuam legíveis porque, na conta pessoal, o `user_id` é o tenant. O storage recusa ler chave fora desses dois prefixos do tenant da prova (`409 integrity_violation`, evento crítico `reason=key_outside_tenant`).
  - **Manifest:** passa a registrar `tenant_id` e `created_by_user_id`, protegidos pelo hash da prova. A verificação pública continua devolvendo só `found`, `registered_at` e `kind`.
  - **E-mail do responsável:** o detalhe traz `created_by_user_id`; `owner_email` só vem quando quem vê é o autor (o storage não conhece o e-mail dos outros membros). A web trata o `null` e exibe o nome dos autores na listagem da organização via lista de membros (#32 / PR #154).
  - **Job da fila:** leva só o id da captura; o tenant vem da linha (a #108 tinha posto o tenant no job, e um worker antigo quebraria com 3 argumentos durante o deploy).
  - **Rollout:** o storage aceita o `metadata` antigo (só `user_id`, conta pessoal) enviado por um worker de captura ainda não atualizado. As migrations `capture 0004` e `storage 0003` copiam a tabela (escrita bloqueada) e, como a `payment 0004`, falham se um pod antigo gravar entre o backfill e o `NOT NULL`.
  - **Downgrade:** recusado se houver captura ou prova de organização.
  - **Fora do escopo:** o snapshot `author_oab_*` e as permissões finas por prova (toda prova do tenant é visível a todos os membros).
- **Tenant nos eventos de auditoria (#110):**
  - **Rollout:** um produtor novo que envia `tenant_id` a um monitoring ainda antigo recebe `422` (`extra="forbid"`) e o evento cai no log de fallback (`audit_fallback=true`) durante o deploy. Aceito; subir o monitoring (migration `0003`) antes dos produtores evita a janela.
  - **Fora de requisição:** o worker de captura e o webhook do PIX não têm `CurrentUser`, então passam o `tenant_id` explicitamente (o webhook da linha do pedido ou do `external_reference`, #108; o worker de captura da linha da captura, #109).
  - **Recusas não entram na trilha alheia:** `auth.organization.access_denied` e a recusa do `auth.session.context_switched` (`not_a_member`) usam um id vindo da URL ou do corpo de quem não é membro; gravá-lo como tenant deixaria qualquer pessoa escrever na trilha de outra organização. Esses eventos herdam o tenant ativo do ator. Consequência: o admin não vê as tentativas de acesso de estranhos.
  - **Eventos antigos:** ficam com `tenant_id` nulo e não aparecem na trilha de nenhuma organização (não há backfill: mudaria o hash).
  - **Defasagem do token:** o tenant do evento vem do access token (até 900 s), como o papel (#104, #105).
- **Governança e revisão do modelo**: desde a ADR-026, a equipe de desenvolvimento assumiu integralmente as decisões arquiteturais do projeto (sem obrigatoriedade de aceite da equipe arquiteta inicial). O desvio "banco central compartilhado" está na ADR-020.

## Como verificar

- `uv run pytest`: suíte padrão em SQLite/memória (`pyproject.toml` exclui os marcadores `mysql`, `minio` e `redis`), cobrindo tipos, convenções, modelos e regras de domínio.
- `make db-test-contract`: sobe um MySQL 8.4 descartável na porta `3317` com `docker/mysql/init` e executa `uv run pytest -m mysql` (`libs/python/common/tests/mysql` e `services/*/tests/mysql`): valida privilégios mínimos, sessão em UTC, tipos físicos, poda de partição (`test_tenant_partitioning.py`, #101), todas as migrations e cenários concorrentes de `auth` (`0001`–`0013`), `notification` (`0001`–`0002`), `monitoring` (`0001`–`0003`, cadeia de hash e consumidor), `payment` (`0001`–`0008`, saldo/ledger/webhooks/partição), `capture` (`0001`–`0005`) e `storage` (`0001`–`0005`).
- `make db-test-migrations`: no mesmo MySQL descartável, roda os 6 passos da seção 11 (`heads`, `upgrade head`, `check`, `downgrade base`, `upgrade head` e conferência de `alembic_version_<serviço>`) para os 6 serviços com banco (`auth`, `capture`, `monitoring`, `notification`, `payment`, `storage`).
- `make redis-test`: sobe um Redis 8.4 descartável na porta `6390` e executa `uv run pytest -m redis` (relay de outbox, consumo com `XREADGROUP`/`XAUTOCLAIM` e DLQ).
- `make db-test`: executa os três alvos acima (`db-test-contract`, `db-test-migrations` e `redis-test`); é o que o job `database` do CI executa.
- `make storage-test-lock` e `make storage-test-s3`: sobem um MinIO descartável com `docker/minio/init.sh` para validar Object Lock COMPLIANCE (`test-object-lock.sh`) e rodar `uv run pytest -m minio services/storage` (`services/storage/tests/minio/test_s3_store.py`).
