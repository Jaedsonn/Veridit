# Veriditi
[![CI](https://github.com/Jaedsonn/Veredict/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Jaedsonn/Veredict/actions/workflows/ci.yml?query=branch%3Amain)

O Veriditi é uma plataforma de captura e preservação de provas digitais, construída em
**Arquitetura Baseada em Serviços** ([ADR-005](docs/adr/0005-arquitetura-baseada-em-servicos.md)):
uma web Next.js (BFF) fala com um único gateway, que valida o JWT e repassa as chamadas aos serviços de
autenticação, pagamento, notificação e monitoramento, com bancos separados por serviço no MySQL.
A Sprint 1 entrega cadastro (pessoa ou advogado, com CPF e OAB) com verificação de e-mail, login,
perfil, recuperação de senha, compra de créditos com PIX sandbox e trilha de auditoria; o restante do
escopo está em [`docs/requisitos.md`](docs/requisitos.md).

```mermaid
flowchart LR
    U(["Usuário"]) --> WEB["web (Next.js BFF)"]
    WEB --> GW["gateway"]
    GW --> AUTH["auth"]
    GW --> PAY["payment"]
    PAY -- "eventos" --> MON
    PAY --> DB1
    AUTH -- "pede e-mail" --> NOTIF["notification"]
    AUTH -- "eventos" --> MON["monitoring"]
    NOTIF -- "eventos" --> MON
    NOTIF --> MAIL["Mailpit (SMTP de dev)"]
    AUTH --> DB1[("MySQL: veriditi")]
    NOTIF --> DB1
    MON --> DB2[("MySQL: veriditi_logs")]
    STO["storage"] --> MINIO[("MinIO: evidences")]
    STO --> DB1
    STO -- "eventos" --> MON

    REDIS["Redis: rate limit distribuído"]:::s2 -.-> GW
    OUTBOX["Outbox de notificação"]:::s2 -.-> NOTIF
    MFA["MFA"]:::s2 -.-> AUTH
    PIX["Provedor PIX real e webhook (#23)"]:::s2 -.-> PAY
    GW --> CAP["capture"]
    CAP --> RED[("Redis: capture:jobs")]
    RED --> WK["capture-worker"]
    WK --> STO
    CAP --> PAY
    ORGS["Organizações, membros e papéis (ADR-026)"]:::s2 -.-> AUTH
    PART["Partição por tenant_id (ADR-027, #101)"]:::s2 -.-> DB1

    classDef s2 stroke-dasharray: 5 5,fill:none
```

Linhas tracejadas são a Sprint 2, ainda não implementadas. Na Sprint 2, o dono dos dados passa a ser o **tenant**: uma
organização ou a conta pessoal do usuário
([ADR-026](docs/adr/0026-bancos-de-dados-com-organizacoes.md)). O gateway valida o JWT e repassa
aos serviços quem é o usuário (`X-User-Id`), em qual tenant ele está agindo (`X-Tenant-Id`) e com
qual papel (`X-Tenant-Role`: `admin` ou `member`); o serviço confere o papel antes de agir.
No MySQL, as tabelas de cliente serão particionadas por `HASH(tenant_id)` em 8 partições, e a consulta de um
tenant lê só a partição dele; tenants diferentes podem dividir a mesma partição, então não é isolamento físico
([ADR-027](docs/adr/0027-adicao-organizacoes-banco-de-dados.md), detalhamento da #101). As chamadas entre
serviços são HTTP internas com `X-Internal-Token` (e, na Sprint 2, o mesmo contexto do tenant), sem passar
pelo gateway ([ADR-016](docs/adr/0016-comunicacao-interna-http-fire-and-forget.md)); `auth` e `notification` usam o banco
`veriditi` (cada um com seu usuário e suas tabelas), assim como o `payment` e o `storage`, e só o `monitoring`
escreve em `veriditi_logs`. O `storage` não tem rota no gateway: só a captura o chama.

```
veriditi/
├── apps/
│   └── web/                  # Next.js 16 (App Router, TS, Tailwind)
├── services/
│   ├── gateway/              # API Gateway (sem banco), único backend com porta pública
│   ├── auth/                 # Autenticação (banco veriditi)
│   │   ├── src/auth_service/
│   │   ├── migrations/       # Alembic do serviço (alembic_version_auth)
│   │   ├── tests/
│   │   └── Dockerfile
│   ├── notification/         # Notificações por e-mail (banco veriditi)
│   ├── payment/              # Pacotes, pedidos PIX e carteira de créditos (banco veriditi)
│   ├── storage/              # Provas no MinIO com SHA-256 e manifest (banco veriditi)
│   ├── capture/              # Pedido de captura, fila capture:jobs (Redis) e worker (banco veriditi)
│   └── monitoring/           # Trilha de auditoria (banco veriditi_logs)
├── libs/
│   └── python/common/        # Infra compartilhada: settings, conexão, tipos, health
├── docker/mysql/init/        # Bancos e usuários MySQL (só rodam com o volume vazio)
├── docker/minio/             # MinIO compilado do código oficial, bucket com Object Lock e testes
├── packages/                 # (futuro) pacotes TS compartilhados
├── docker-compose.yml
├── Makefile
├── package.json              # npm workspaces
└── pyproject.toml            # uv workspace (um único uv.lock)
```

## Documentação

| Documento | Conteúdo |
| --------- | -------- |
| [Requisitos e escopo](docs/requisitos.md) | RF01–RF27, RNF01–RNF09, escopo das sprints e rastreabilidade |
| [Novos requisitos](docs/novos-requisitos.md) | Demanda de organizações, papéis, isolamento por tenant (RF23–RF26, RNF09), decisões das ADRs 026–028 e fechamento de ~90% dos requisitos |
| [ADRs](docs/adr/README.md) | Decisões de arquitetura e desvios em relação ao documento original |
| [Banco de dados](docs/banco-de-dados.md) | Modelo de dados, posse por serviço, particionamento por tenant, outbox e 36 migrations ativas |
| [SOLID e arquitetura](docs/solid.md) | Onde e por que cada princípio SOLID e a arquitetura SBA foram aplicados em todos os serviços, com links para o código |
| [Uso de IA](docs/uso-de-ia.md) | Declaração de transparência sobre ferramentas de IA (Antigravity, Claude Code e Codex) e autoria humana das ADRs 026–028 |

Sistema publicado: **pendente** (entrega via VM no #17).

## Pré-requisitos

Node 22+, [uv](https://docs.astral.sh/uv/), Docker com Compose.

## Setup

```bash
make install   # npm install + uv sync + cria .env + par RS256 e chaves do CPF (make keys)
make up        # sobe mysql + migrations + serviços + web
```

O auth assina o access token com `JWT_PRIVATE_KEY` e o gateway valida com
`JWT_PUBLIC_KEY`; **o gateway não sobe sem a chave pública**. Quem já tinha
`.env` roda `make keys`, que grava o par no `.env` sem imprimir a chave e não
mexe num par já existente. `make keys force=1` troca o par: reinicie auth e
gateway, e as sessões abertas caem.

O `.env.example` fica só com `JWT_PRIVATE_KEY=` e `JWT_PUBLIC_KEY=` vazios. Um
par preenchido ali seria copiado para todo `.env` novo, o `make keys`
responderia "já existem" e todo ambiente passaria a usar uma chave privada
conhecida, que assina token válido para qualquer usuário.

O auth também precisa de `CPF_ENCRYPTION_KEY` e `CPF_HMAC_KEY`, que cifram o CPF
e geram o índice que impede CPF repetido ([ADR-024](docs/adr/0024-cifragem-do-cpf.md));
**o auth não sobe sem elas**. O `make keys` preenche só as que estiverem vazias e
nunca as troca, nem com `force=1`: com outra chave de cifra, os CPFs já gravados
não podem mais ser lidos. Elas também ficam vazias no `.env.example`.

O mesmo vale para a `MFA_ENCRYPTION_KEY` (chave Fernet que cifra o segredo TOTP de cada
usuário, #18): o `make keys` a gera se estiver vazia e nunca a troca. Ao atualizar um
`.env` antigo, rode `make keys` antes do `make up`, ou o auth não sobe.

| O quê                     | URL                                |
| ------------------------- | ---------------------------------- |
| Web                       | http://localhost:3000              |
| Health agregado (web)     | http://localhost:3000/api/health   |
| Gateway (só `/api/*` e `/health/*`) | http://127.0.0.1:8080/health/ready |
| Mailpit (e-mails de dev)  | http://localhost:8025              |
| Mailpit SMTP              | localhost:1025 (`MAILPIT_SMTP_PORT`) |
| MySQL (host)              | localhost:3307                     |
| MinIO, console (só dev)   | http://localhost:9001              |
| MinIO, API S3 (só dev)    | http://localhost:9000              |

O gateway **não expõe `/docs`, `/redoc` nem `/openapi.json`**
(`docs_url`, `redoc_url` e `openapi_url` ficam `None` em
[`main.py`](services/gateway/src/gateway_service/main.py#L59-L61)): a documentação das rotas é a tabela
de [API Gateway](#api-gateway). O `/docs` de cada serviço interno existe só na rede do compose.

As portas do host vêm do `.env` (`WEB_PORT`, `GATEWAY_PORT`, `MAILPIT_UI_PORT`,
`MAILPIT_SMTP_PORT`, `DB_PORT`, `MINIO_API_PORT`, `MINIO_CONSOLE_PORT`). `auth`, `notification`, `monitoring`, `payment` e `storage` não
publicam porta: só o gateway e a web são acessíveis de fora da rede do compose.
Em dev, todas as portas publicadas (MySQL, Mailpit, MinIO, gateway e web) ficam presas a
`127.0.0.1`; o MinIO só publica a API e o console para inspeção em dev, e em produção fica só
na rede interna, acessado pelo serviço de armazenamento. Para web e gateway isso é requisito de segurança: o gateway confia no
`X-Forwarded-For` que a web repassa, e o Next só preenche esse header quando ele
não veio, então uma web exposta na LAN deixaria qualquer máquina forjar o IP
usado no rate limit e no `actor_ip` (veja [API Gateway](#api-gateway)). O SMTP do Mailpit também é
publicado, por decisão consciente: sem ele o `make dev s=notification` fora do
Docker não teria onde entregar e-mail. Ao mudar o `MAILPIT_SMTP_PORT`, mude
também o `SMTP_PORT` do `.env`, que é a porta usada pelo notification fora do
Docker. Dentro do compose o notification usa sempre `mailpit:1025`.

## Demonstração

Com `make up` rodando (web em http://localhost:3000, Mailpit em http://localhost:8025, gateway em
http://127.0.0.1:8080):

1. Abra http://localhost:3000/cadastro e crie uma conta (senha com 10+ caracteres, letra e número).
   Escolha o tipo de conta e informe um CPF válido, como `529.982.247-25`; como advogado, informe
   também o número, a UF e o tipo da inscrição na OAB.
2. Abra o Mailpit em http://localhost:8025 e copie o código de 6 dígitos do e-mail de verificação.
3. Informe o código em http://localhost:3000/verificar-email.
4. Entre em http://localhost:3000/entrar com o e-mail e a senha.
5. Em http://localhost:3000/perfil, confira o tipo de conta e o CPF mascarado, edite o nome e salve.
6. Em http://localhost:3000/creditos, escolha um pacote (básico, médio ou premium), preencha os
   dados de faturamento e continue. Na tela do PIX, use "Simular pagamento": o provedor é o sandbox
   ([ADR-025](docs/adr/0025-provedor-pix-sandbox-e-faturamento.md)) e nada é cobrado. O saldo aparece
   no painel e em http://localhost:3000/creditos/extrato.
7. Num terminal, rode `make audit-tail`: aparecem `auth.user.registered`, `notification.email.sent`,
   `payment.order.paid`, `payment.credits.credited` e os demais eventos do fluxo (Ctrl-C para sair;
   `n=30` mostra mais histórico).

### Pagamento real com o Mercado Pago (#23)

Com `PAYMENT_PROVIDER=mercadopago` o PIX é cobrado pelo Mercado Pago e confirmado por um webhook
assinado ([ADR-025](docs/adr/0025-provedor-pix-sandbox-e-faturamento.md)). O sandbox continua sendo o
padrão e não precisa de nada disto.

1. No painel do Mercado Pago, crie uma aplicação e use as **credenciais de teste** (e um usuário
   comprador de teste) até validar o fluxo. Copie o *Access Token* de teste.
2. Em "Webhooks" da aplicação, cadastre a URL `https://<origem pública>/api/webhooks/payments/mercadopago`,
   marque só o evento **Pagamentos** e copie a **assinatura secreta** gerada.
3. No `.env`: `PAYMENT_PROVIDER=mercadopago`, `MERCADOPAGO_ACCESS_TOKEN`, `MERCADOPAGO_WEBHOOK_SECRET`,
   `PUBLIC_BASE_URL` (a origem do passo 2) e `ORDER_TTL_MINUTES` de 30 ou mais (validade mínima do PIX
   deles). Sem qualquer um destes o payment **não sobe**, com a mensagem do que falta. No minikube, as
   mesmas chaves vão no Secret `veriditi-env`; nunca em arquivo versionado.
4. O `simulate-payment` deixa de existir (404) com o provedor real. Pague o PIX pelo app de teste do
   Mercado Pago; o aviso chega ao gateway, o payment consulta o pagamento e credita uma vez só.

**Pagar no Mercado Pago (Checkout Pro, #115):** `POST /api/orders` aceita `payment_method` (`pix`,
o padrão, ou `mercadopago`). No segundo, a resposta traz `checkout_url` (sem PIX copia-e-cola) e a web
redireciona a pessoa para lá; ao pagar, ela volta para `/creditos/pedidos/{id}`. Voltar pela
`back_url` **não credita**: quem credita é o webhook acima, que acha o pedido pelo
`external_reference`. Com credenciais de teste, use `MERCADOPAGO_USE_SANDBOX_CHECKOUT=true`. No
sandbox do Veriditi, o `checkout_url` aponta para `/creditos/pedidos/{id}/pagar-simulado` (#116). Uma
tentativa recusada no Checkout Pro não encerra o pedido: a pessoa pode tentar outro cartão.

Como funciona, em uma linha: o aviso só diz **qual** pagamento mudou; o status e o valor vêm de uma
consulta autenticada, o pedido é achado pelo `external_reference` (`<tenant>:<pedido>`) e uma tabela de
avisos (`payment_webhook_events`) mais um reconciliador a cada 30 s cobrem quedas do processo e do
provedor. Pagamento aprovado de pedido já vencido **é creditado** (o dinheiro entrou) e deixa o evento
`payment.order.paid_after_expiry` na auditoria; valor diferente do pedido falha o pedido sem creditar
(`payment.order.amount_mismatch`). Estorno de crédito por devolução no provedor fica fora do escopo:
só gera auditoria e log de erro para o operador.

## Variáveis de ambiente

Todas vêm do `.env`, criado pelo `make install` a partir do `.env.example`, que traz os
comentários completos e as regras de formato. Esta tabela é o índice:

| Variável | Para quê | Detalhes |
| -------- | -------- | -------- |
| `MYSQL_ROOT_PASSWORD` | Senha do root, só no initdb do MySQL | [Banco](#banco) |
| `DB_MIGRATOR_PASSWORD` | Senha do `migrator`, que faz o DDL | [Banco](#banco) |
| `AUTH_DB_PASSWORD` | Senha do usuário de runtime do auth | [Banco](#banco) |
| `NOTIFICATION_DB_PASSWORD` | Senha do usuário de runtime do notification | [Banco](#banco) |
| `PAYMENT_DB_PASSWORD` | Senha do usuário de runtime do payment | [Banco](#banco) |
| `STORAGE_DB_PASSWORD` | Senha do usuário de runtime do storage | [Banco](#banco) |
| `LOGS_DB_PASSWORD` | Senha do `veriditi_logs_writer`, do monitoring | [Banco](#banco) |
| `DB_HOST` | Host do MySQL no `make dev`/`migrate`; no compose é `mysql` | [Hot reload](#desenvolvimento-com-hot-reload) |
| `DB_PORT` | Porta do MySQL publicada no host (3307) | [Hot reload](#desenvolvimento-com-hot-reload) |
| `MONITORING_URL` | URL do monitoring no `make dev` | [Logs](#logs-e-x-request-id) |
| `NOTIFICATION_URL` | URL do notification no `make dev` | [Logs](#logs-e-x-request-id) |
| `PAYMENT_URL` | URL do payment para o gateway no `make dev` (no compose, `http://payment:8000`) | [API Gateway](#api-gateway) |
| `STORAGE_URL` | URL do storage para o gateway no `make dev` (no compose, `http://storage:8000`) | [API Gateway](#api-gateway) |
| `CAPTURE_URL` | URL do capture para o gateway no `make dev` (no compose, `http://capture:8000`) | [API Gateway](#api-gateway) |
| `CAPTURE_DB_PASSWORD` | Senha do usuário de runtime do capture | [Banco](#banco) |
| `REDIS_URL`, `REDIS_PORT` | Redis da fila `capture:jobs` (`make dev`) e a porta publicada em dev | [Captura de provas](#captura-de-provas) |
| `EVENTS_TRANSPORT` | `outbox` (padrão) ou `http`: como auditoria e e-mails saem dos serviços | [Eventos](#eventos-outbox-redis-streams-e-dlq-37) |
| `CAPTURE_PRICE_SCREENSHOT`, `CAPTURE_PRICE_VIDEO` | Créditos por captura de tela e por vídeo (1 e 3) | [Captura de provas](#captura-de-provas) |
| `CAPTURE_CONCURRENCY` | Capturas simultâneas por worker, cada uma uma aba do Chromium (2) | [Captura de provas](#captura-de-provas) |
| `CAPTURE_EGRESS_IP` | IP público de saída registrado no manifest; vazio usa o da interface | [Captura de provas](#captura-de-provas) |
| `MAX_VIDEO_MB` | Tamanho máximo do vídeo gravado (100 MB); acima, a captura falha e estorna | [Captura de provas](#captura-de-provas) |
| `AUDIT_ADMIN_EMAILS` | E-mails que recebem a âncora diária da trilha (`make audit-anchor`), separados por vírgula | [Trilha de auditoria](#trilha-de-auditoria) |
| `PAYMENT_PROVIDER` | Provedor PIX: `sandbox` (padrão) ou `mercadopago` (#23) | [Pagamento real](#pagamento-real-com-o-mercado-pago-23) |
| `ORDER_TTL_MINUTES` | Validade do pedido e do PIX em minutos (30); com o Mercado Pago, no mínimo 30 | [Pagamento real](#pagamento-real-com-o-mercado-pago-23) |
| `MERCADOPAGO_ACCESS_TOKEN` | Access Token da aplicação (de teste até validar); só com `mercadopago` | [Pagamento real](#pagamento-real-com-o-mercado-pago-23) |
| `MERCADOPAGO_WEBHOOK_SECRET` | Assinatura secreta de "Webhooks" da aplicação; só com `mercadopago` | [Pagamento real](#pagamento-real-com-o-mercado-pago-23) |
| `MERCADOPAGO_USE_SANDBOX_CHECKOUT` | `true` com credenciais de teste: abre o `sandbox_init_point` no Checkout Pro | [Pagamento real](#pagamento-real-com-o-mercado-pago-23) |
| `PUBLIC_BASE_URL` | Origem pública do gateway, que monta a URL do webhook; só com `mercadopago` | [Pagamento real](#pagamento-real-com-o-mercado-pago-23) |
| `INTERNAL_API_TOKEN` | Token das chamadas internas (mínimo de 16 caracteres) | [Logs](#logs-e-x-request-id) |
| `LOG_LEVEL` | Nível dos logs JSON | [Logs](#logs-e-x-request-id) |
| `JWT_PRIVATE_KEY` | Chave privada RS256 do auth, gerada por `make keys` | [Setup](#setup) |
| `JWT_PUBLIC_KEY` | Chave pública RS256 do gateway, gerada por `make keys` | [Setup](#setup) |
| `JWT_ISSUER` | Claim `iss`, igual no auth e no gateway | [API Gateway](#api-gateway) |
| `JWT_AUDIENCE` | Claim `aud`, igual no auth e no gateway | [API Gateway](#api-gateway) |
| `TRUSTED_PROXIES` | Proxies cujo `X-Forwarded-For` o gateway aceita | [API Gateway](#api-gateway) |
| `VERIFICATION_PEPPER` | Pepper do HMAC dos códigos de verificação (mínimo de 16 caracteres) | [`docs/solid.md`](docs/solid.md) |
| `CPF_ENCRYPTION_KEY` | Chave AES-256-GCM do CPF (base64 de 32 bytes), gerada por `make keys` e nunca trocada | [Setup](#setup) |
| `CPF_HMAC_KEY` | Chave do índice HMAC do CPF (base64 de 32 bytes, diferente da anterior), gerada por `make keys` | [Setup](#setup) |
| `MFA_ENCRYPTION_KEY` | Chave Fernet do segredo TOTP, gerada por `make keys` e nunca trocada | [MFA](#mfa-verificação-em-duas-etapas) |
| `MFA_ENFORCED` | 1º login exige configurar o TOTP (padrão `true`) | [MFA](#mfa-verificação-em-duas-etapas) |
| `SMTP_HOST` | Servidor SMTP do notification fora do Docker | [Notificações](#notificações-por-e-mail) |
| `SMTP_PORT` | Porta SMTP fora do Docker | [Notificações](#notificações-por-e-mail) |
| `SMTP_USER` | Usuário SMTP, vazio no Mailpit | [Notificações](#notificações-por-e-mail) |
| `SMTP_PASSWORD` | Senha SMTP, vazia no Mailpit | [Notificações](#notificações-por-e-mail) |
| `SMTP_FROM` | Remetente dos e-mails | [Notificações](#notificações-por-e-mail) |
| `SMTP_STARTTLS` | STARTTLS, para provedor na porta 587 | [Notificações](#notificações-por-e-mail) |
| `SMTP_USE_TLS` | TLS implícito, para provedor na porta 465 | [Notificações](#notificações-por-e-mail) |
| `SMTP_TIMEOUT_SECONDS` | Timeout de cada tentativa de envio | [Notificações](#notificações-por-e-mail) |
| `WEB_URL` | Base dos links dos e-mails e origem do CORS | [Notificações](#notificações-por-e-mail) |
| `TEMPLATE_PREVIEW` | Liga o preview dos e-mails em dev (`/internal/templates/{nome}/preview`) | [Notificações](#notificações-por-e-mail) |
| `GATEWAY_URL` | URL do gateway para a web fora do Docker | [Web sem o backend](#web-sem-o-backend-gateway-mock) |
| `WEB_PORT` | Porta da web no host (3000) | [Setup](#setup) |
| `GATEWAY_PORT` | Porta do gateway no host (8080) | [Setup](#setup) |
| `MAILPIT_UI_PORT` | Porta da UI do Mailpit no host (8025) | [Setup](#setup) |
| `MAILPIT_SMTP_PORT` | Porta SMTP do Mailpit no host (1025) | [Setup](#setup) |
| `MINIO_ROOT_USER` | Administrador do MinIO (só o `minio-init` e o backup usam) | [Object Storage](#object-storage) |
| `MINIO_ROOT_PASSWORD` | Senha do administrador do MinIO (mínimo de 8 caracteres) | [Object Storage](#object-storage) |
| `STORAGE_S3_ACCESS_KEY` | Usuário S3 do serviço de armazenamento (`storage-svc`) | [Object Storage](#object-storage) |
| `STORAGE_S3_SECRET_KEY` | Senha S3 do serviço de armazenamento (mínimo de 8 caracteres) | [Object Storage](#object-storage) |
| `STORAGE_S3_ENDPOINT` | API S3 do MinIO para o storage no `make dev` (no compose, `http://minio:9000`) | [Object Storage](#object-storage) |
| `EVIDENCE_RETENTION_DAYS` | Retenção COMPLIANCE das provas: 1 em dev, 1825 em produção | [Object Storage](#object-storage) |
| `EVIDENCE_PRESIGNED_TTL_SECONDS` | Validade das URLs pré-assinadas de download (300 s) | [Object Storage](#object-storage) |
| `MINIO_API_PORT` | Porta da API S3 no host (9000) | [Setup](#setup) |
| `MINIO_CONSOLE_PORT` | Porta do console do MinIO no host (9001) | [Setup](#setup) |
| `BACKUP_S3_URL` | Destino S3 do `make backup-evidences` | [Object Storage](#object-storage) |
| `BACKUP_S3_ACCESS_KEY` | Usuário do destino do backup | [Object Storage](#object-storage) |
| `BACKUP_S3_SECRET_KEY` | Senha do destino do backup | [Object Storage](#object-storage) |
| `BACKUP_S3_BUCKET` | Bucket do destino do backup | [Object Storage](#object-storage) |

## Operação e referência

### Banco

Os scripts de `docker/mysql/init` (bancos `veriditi` e `veriditi_logs`,
usuário `migrator` e um usuário de runtime por serviço) **só rodam com o volume
vazio**. Ao atualizar para esta versão, ou ao mudar o init:

1. Atualize o `.env` a partir do `.env.example`. As senhas agora são por
   usuário (`DB_MIGRATOR_PASSWORD`, `AUTH_DB_PASSWORD`,
   `NOTIFICATION_DB_PASSWORD`, `PAYMENT_DB_PASSWORD`, `STORAGE_DB_PASSWORD`, `CAPTURE_DB_PASSWORD`, `LOGS_DB_PASSWORD`), e o compose
   recusa subir sem elas. Quem não tinha `.env` pode rodar `make install`.
   Para só acrescentar o `payment_svc`, o `storage_svc` ou o `capture_svc` a um volume existente, sem apagar dados, recrie o
   container do MySQL e reaplique o script de usuários:
   `docker compose up -d --no-deps mysql && docker compose exec mysql bash /docker-entrypoint-initdb.d/02-service-users.sh`.
2. Recrie o volume e suba de novo:

   ```bash
   make reset     # docker compose down -v --remove-orphans
   make up
   ```

Ao atualizar para a versão com CPF (#60), rode `make keys`, `make reset` e `make up`:
a migration `0006` do auth recusa rodar com usuários sem CPF em `users`, e não há
ambiente implantado com dados a preservar (#17).

Migrations que mudam o cadastro (ex.: a `0010` do auth, tenants da #103): rode
`docker compose stop auth` antes do `auth-migrate` e suba o auth novo depois. Um
cadastro feito pelo código antigo durante a migration fica sem tenant pessoal; o
login repara isso sozinho (auditoria `auth.tenant.personal_repaired`), mas parar o
auth evita a janela. A `0012` (#105) exige o auth da #103 ou mais novo, que já grava
o tenant em cada sessão.

`make down`, `make reset` e `make logs` funcionam mesmo com o `.env` antigo
(o `.env.example` preenche só as senhas que faltam), para dar para derrubar o
stack anterior.

As imagens se chamam `veriditi-<serviço>` em qualquer projeto do compose: dois
clones lado a lado (`COMPOSE_PROJECT_NAME` diferente) compartilham a tag, e o
último build vence.

Se o `mysql` ficar `unhealthy` logo na primeira subida, o init falhou (veja
`make logs`, geralmente senha faltando ou com `'`/`\`): corrija o `.env` e rode
`make reset`, porque o init não roda de novo sobre um volume já criado.

O modelo de dados está em [`docs/banco-de-dados.md`](docs/banco-de-dados.md).

### Object Storage

As provas ficam no bucket `evidences` de um **MinIO** ([ADR-019](docs/adr/0019-minio-como-object-storage.md)),
que só o serviço de armazenamento acessa. O projeto MinIO foi arquivado e as imagens
oficiais saíram do ar, então `docker/minio/Dockerfile` **compila o servidor e o `mc` do
código oficial**, em releases fixas, e confere o commit de cada tag.

O `minio-init` roda a cada `make up` ([`docker/minio/init.sh`](docker/minio/init.sh), idempotente):

- **Object Lock em modo COMPLIANCE** com retenção de `EVIDENCE_RETENTION_DAYS` dias
  (1 em dev, 1825 em produção). Até o fim do prazo, ninguém apaga nem altera uma versão,
  nem o administrador. Gravar a mesma chave cria outra versão; a original continua igual.
- **Bucket privado**, sem acesso anônimo. O download sai por URL pré-assinada de
  `EVIDENCE_PRESIGNED_TTL_SECONDS` (5 min) ou pelo próprio armazenamento (#27/#28).
- **Usuário `storage-svc`** com a policy [`storage-svc.json`](docker/minio/policies/storage-svc.json):
  grava, lê, lista e aborta envios em partes; apagar, mexer na retenção ou no versionamento é
  negado explicitamente.

O Object Lock só pode ser ligado na criação do bucket. Se o `minio-init` disser que o bucket
existe sem ele, recrie os volumes com `make reset`. O mesmo vale para os dados: `make reset`
apaga o volume do MinIO junto com o do MySQL, e as provas de dev vão junto.

```bash
make storage-test-lock   # MinIO descartável: prova que nem o storage-svc nem o root apagam uma prova
make storage-test-s3     # adapter S3 do storage contra um MinIO descartável (envio em partes, abort)
```

**Backup.** `make backup-evidences` espelha o bucket em outro provedor S3 (`BACKUP_S3_*` do
`.env`) com `mc mirror`, que só copia e nunca apaga no destino. Para rodar todo dia às 3h, no
crontab da máquina:

```
0 3 * * * cd /caminho/do/Veredict && make backup-evidences >> /var/log/veriditi-backup.log 2>&1
```

Use no destino um bucket também com Object Lock, para o backup ter a mesma garantia.

### Conferência da OAB (operador)

As inscrições na OAB entram `pending`. O operador confere cada uma na consulta
pública do CNA e registra o resultado pela CLI do auth
([ADR-030](docs/adr/0030-verificacao-da-oab.md)); não há rota HTTP para isso.
A CLI usa o usuário de runtime do auth e grava a auditoria no monitoring.

```bash
# verified exige a data da inscrição; --situation omitida não muda a situação
docker compose exec auth python -m auth_service.cli oab-review \
  --registration-id 12 --decision verified --inscribed-at 2019-03-01 \
  --situation active --operator maria \
  --evidence-kind cna_public_lookup --evidence "consulta CNA 2026-12-06 10:42"

# transferência da principal para outra seccional (a origem fica transferred)
docker compose exec auth python -m auth_service.cli oab-transfer \
  --registration-id 12 --to-uf SP --number 123456 --inscribed-at 2019-03-01 \
  --operator maria --evidence-kind document --evidence "protocolo 987"
```

Em dev, sem Docker: `cd services/auth && uv run python -m auth_service.cli --help`.
Saída `0` é sucesso, `1` erro de regra (inscrição não encontrada, já verificada em
outra conta) e `2` argumento inválido. `--evidence` é uma referência (protocolo,
data da consulta, nome do arquivo), nunca uma cópia dos dados do CNA: até 80
caracteres sem acento, vírgula ou `@`, e sem CPF nem números de 9 ou mais dígitos.

### Desenvolvimento com hot reload

```bash
make db                          # só o MySQL no Docker
make migrate                     # migrations de todos os serviços (ou s=auth)
make dev s=auth                  # terminal 1 (s=gateway|auth|notification|monitoring|payment|storage|capture)
make dev-web                     # terminal 2
make migration s=auth m="msg"    # nova revisão autogerada
make test                        # testes sem MySQL (ou s=auth)
make cov                         # testes com cobertura mínima de 70% (ou s=auth|common)
make db-test                     # contrato + migrations num MySQL descartável (porta 3317)
```

| Serviço      | `make dev` |
| ------------ | ---------- |
| gateway      | 8080       |
| auth         | 8001       |
| notification | 8002       |
| monitoring   | 8003       |
| payment      | 8004       |
| storage      | 8005       |
| capture      | 8006       |

`make help` lista todos os comandos.

### Testes

| Camada | O que prova | Onde | Local | CI |
| --- | --- | --- | --- | --- |
| Unitário | Casos de uso e adaptadores com fakes em memória | `services/<s>/tests/test_*.py` | `make test` | `tests (<s>)` |
| API | Rotas pela fixture `client` (`httpx.AsyncClient` + `ASGITransport`), sem rede | Testes que pedem `client`: `test_health.py` (auth), `test_proxy_api.py` e `test_cors.py` (gateway), `test_notifications_api.py` (notification), `test_events_api.py` (monitoring) | `make test` | `tests (<s>)` |
| Contrato | Rotas do gateway existem no OpenAPI do auth | `services/auth/tests/test_gateway_contract.py` | `make test s=auth` | `tests (auth)` |
| MySQL real | Privilégios (1142/1044), DDL físico, UTC e migrations | `tests/mysql/` (marcador `mysql`) | `make db-test` | `database` |
| MinIO real | Adapter S3 do storage: envio em partes com Object Lock, abort e exclusão negada | `services/storage/tests/minio/` (marcador `minio`) | `make storage-test-s3` | `object-storage` |
| Web | Funções puras de `src/lib` (vitest) | `apps/web/src/**/*.test.ts` | `npm run test:web` | `web` |

`make cov` roda o mesmo comando da matriz `tests` do CI e falha abaixo de 70% (linhas e desvios) em cada serviço e na lib comum (`s=common`). Os testes `mysql` e `minio` não entram na medição: rodam nos jobs `database` e `object-storage`. O `UPDATE` e o `DELETE` negados em `audit_events` são provados por `test_writer_can_only_append`, em `services/monitoring/tests/mysql/`. O teste de contrato roda sempre: toda rota do gateway com upstream `auth` precisa existir no OpenAPI do auth.

### Logs e X-Request-ID

Os serviços escrevem uma linha JSON por evento no stdout, inclusive as do
uvicorn ([ADR-012](docs/adr/0012-geracao-de-logs-estruturados.md)):

```json
{"route": "/api/me", "upstream": "auth", "user_id": 42, "method": "GET", "path": "/api/me", "status_code": 200, "duration_ms": 4.12, "event": "request_finished", "request_id": "3f2b8c1e-8a4e-4a39-9a2b-1f1e0c9d7a55", "level": "info", "logger": "veriditi_common.middleware", "service": "gateway", "timestamp": "2026-11-12T05:26:22.960365Z"}
```

Toda resposta traz o `X-Request-ID`. O gateway sempre gera um UUID4 novo e
ignora o do cliente (`RequestContextMiddleware(trust_request_id=False)`); os
serviços internos aceitam o que o gateway manda, se for um UUID válido, e só
geram um quando ele falta. `route`, `upstream` e `user_id` entram no log de
acesso do gateway por `set_log_fields`. Para seguir uma requisição, `make logs | grep <request_id>`. O
acesso a `/health/*` só aparece com `LOG_LEVEL=DEBUG`.

A redação troca por `[redacted]` o valor de chaves sensíveis, em qualquer
nível do evento (`is_sensitive_key` em `veriditi_common/logging.py`):

- o nome é normalizado: camelCase, acentos, `-`, `.`, `:`, `/`, espaço e `2FA`
  (`apiKey`, `X-Api-Key`, `auth.code`, `código` e `2FACode` viram `api_key`, `x_api_key`,
  `auth_code`, `codigo` e `2fa_code`);
- é sensível o nome que contém `password`, `passphrase`, `secret`, `token`,
  `authorization`, `cookie`, `credential`, `signature`, `private_key`,
  `api_key`, `access_key`, `signing_key`, `encryption_key`, `session_key`,
  `database_url`, `otpauth` ou `passcode`, ou que tem um segmento `otp`, `pin`, `pwd`, `senha`,
  `jwt`, `dsn`, `hmac`, `seed` e afins;
- `code`, `codes`, `codigo` e `codigos` sozinhos são sensíveis; com mais segmentos, só
  quando o segmento logo antes é prefixo de segredo (`verification_code`,
  `recovery_codes`, `one_time_code`...) ou, em português, quando o logo depois é um
  qualificador (`codigo_verificacao`). `status_code`, `email_error_code`, `zip_code` e
  `codigo_postal` não são: por isso o código de erro de negócio vai em `error_code`;
- metadados do segredo não são redigidos (`token_type`, `token_id`,
  `password_changed_at`, `has_password`...);
- pares `(nome, valor)` são tratados como headers quando o nome é bytes ou a
  chave pai contém `header`.

Nas exceções, tipo e frames sempre saem. A mensagem só é redigida em erros de
banco (que ganham `db_errno`, como 1062) e em `ValidationError`. A redação é por
nome de chave: não logue `str(exc)` nem interpole valores no evento.

Os erros seguem `{"detail": {"code": "...", "message": "...", ...extras}}`, o
formato lido por `apps/web/src/lib/errors.ts`; o 422 de validação mantém o
formato do FastAPI (`loc`, `msg` e `type`), sem `input` nem `ctx`, que repetiriam a
entrada. Falhas de entrega ao monitoring e ao notification não
quebram a requisição: aparecem no log com `audit_fallback=true` e
`notification_fallback=true`.

| Variável | Uso |
| -------- | --- |
| `LOG_LEVEL` | `DEBUG`, `INFO` (padrão), `WARNING` ou `ERROR` |
| `INTERNAL_API_TOKEN` | Mínimo de 16 caracteres; gateway, auth, notification e monitoring não sobem sem ele |
| `MONITORING_URL`, `NOTIFICATION_URL` | Só no `make dev`; o compose fixa `http://monitoring:8000` e `http://notification:8000` |

### Eventos: outbox, Redis Streams e DLQ (#37)

Auditoria e e-mails não saem mais por HTTP direto: cada produtor (auth, payment, capture e seu worker, storage, notification) grava o evento na tabela `<serviço>_outbox`, e um relay no próprio processo o publica no Redis Streams (`events.audit` para o monitoring, `events.notifications` para o notification). Os consumidores confirmam (`XACK`) só depois de gravar; um evento repetido é confirmado sem erro. No payment, os eventos de dinheiro entram na mesma transação do crédito/débito. Detalhes na [ADR-031](docs/adr/0031-outbox-e-redis-streams.md).

- `EVENTS_TRANSPORT=outbox` (padrão) ou `http` (volta ao envio direto da ADR-016). Com `outbox`, `REDIS_URL` é obrigatório.
- Relay parado: o log `outbox_stale` aparece quando a linha mais antiga não publicada passa de 5 min.
- Mensagem que falha mais de 5 vezes vai para `<stream>.dlq`. Depois de corrigir a causa, devolva-as ao stream:

```bash
make dlq-replay stream=events.audit
```

  `n=100` limita a quantidade e `url=redis://...` aponta para outro Redis. Só as mensagens reenviadas saem da DLQ.
- `make redis-test` roda os testes com um Redis descartável (`make db-test` também).

### Trilha de auditoria

O monitoring grava os eventos do `HttpAuditLogger` em `veriditi_logs.audit_events`,
append-only: o `veriditi_logs_writer` só tem `SELECT` e `INSERT`
([ADR-015](docs/adr/0015-log-storage-em-database-mysql-separada.md)). As rotas são
internas, exigem `X-Internal-Token` e não passam pelo gateway:

- `POST /internal/events` responde `202 {"status":"accepted"}`, inclusive no reenvio
  do mesmo `event_id`, que não duplica;
- o corpo vai até 64 KiB (acima, `413 payload_too_large`) e o `metadata` até 16 KiB em
  JSON e 8 níveis de aninhamento (acima, 422; com uns 10 mil níveis o `json.loads` desiste
  antes e a resposta é `400 http_error`);
- `GET /internal/events` filtra por `actor_id`, `tenant_id`, `action` e `[from, to)` e pagina por
  `after_id` (`limit` até 200, `next_cursor` nulo na última página). No fuso, use `Z` ou
  `%2B00:00`: um `+` cru na URL vira espaço e dá 422. O cursor pagina eventos já
  gravados; não use `after_id` para acompanhar a cauda, porque um `id` menor pode ser
  confirmado depois de um maior.

Para acompanhar os eventos em tempo real, `make audit-tail` (`n=<qtd>` define quantos eventos
do histórico aparecem primeiro; Ctrl-C sai). Ele consulta o monitoring de 2 em 2 segundos
por `from=` e imprime só `event_id` novos; um evento com `occurred_at` mais de 2 min atrás, ou além de 200 por janela, não aparece na cauda (só no histórico inicial). Para uma consulta pontual com filtros:

```bash
docker compose exec monitoring python -c "import os, urllib.request as u; r = u.Request('http://127.0.0.1:8000/internal/events?actor_id=42&from=2026-11-12T00:00:00Z&limit=20', headers={'X-Internal-Token': os.environ['INTERNAL_API_TOKEN']}); print(u.urlopen(r).read().decode())"
```

O `metadata` passa pela mesma redação dos logs antes de ser gravado: o valor de chave
sensível vira `[redacted]` e a chave fica. A redação é por nome de chave, então o
produtor não deve pôr segredo no valor de chaves neutras (`note`, `detail`).

**Cadeia de hash** (#34, ADR-001). Cada evento guarda `prev_hash` e
`hash = SHA-256(prev_hash || JSON canônico do evento)`; o primeiro encadeia em 64 zeros.
Alterar um evento muda o hash dele, apagar um quebra o `prev_hash` do seguinte, e cortar o
fim da trilha deixa a cabeça da cadeia (`audit_chain_head`) apontando para um hash que
sumiu. Os INSERTs são serializados pelo `SELECT ... FOR UPDATE` na cabeça.

- `GET /internal/audit/verify-chain?from_id=` percorre a cadeia e responde
  `{valid, checked, last_id, last_hash}` ou, quebrada, o primeiro `broken_id` e o
  `reason` (`hash`, `prev_hash` ou `head`).
- `make audit-anchor` confere a cadeia, registra o hash do último evento (a **âncora**) no
  log e o envia por e-mail (template `audit_anchor`) para `AUDIT_ADMIN_EMAILS`. Sai com 1
  quando a cadeia está quebrada. Para rodar todo dia às 6h, no crontab da máquina:

```
0 6 * * * cd /caminho/do/Veredict && make audit-anchor >> /var/log/veriditi-anchor.log 2>&1
```

- `GET /api/audit/me?cursor=&action=` (pelo gateway, com sessão) lista os eventos do
  próprio usuário, mais recentes primeiro, com a ação em linguagem amigável (`label`) e sem
  o `metadata`. A tela é a #36.
- `GET /api/audit/tenant?cursor=&action=` (pelo gateway, com sessão) lista os eventos do
  tenant ativo (a organização), mais recentes primeiro, no mesmo formato mais o `actor_id`
  de cada um, sem e-mail nem nome (#110). Só `admin` (`members:manage`); `member` recebe 403.
  O tenant vem do token, e um `tenant_id` na query é ignorado. Eventos anteriores à migration
  `0003` e os de trabalho fora de requisição (captura, webhook do PIX) não têm tenant.
- `GET /internal/events` também filtra por `resource_type` e `resource_id`: é a base da
  linha do tempo da prova, que o armazenamento expõe na #28.

### Notificações por e-mail

O notification envia os e-mails transacionais (RF11) a partir de pedidos dos outros
serviços, feitos com o `HttpNotifier` da lib. A rota é interna, exige
`X-Internal-Token` e não passa pelo gateway:

```http
POST /internal/notifications
{"idempotency_key": "email_verification:42", "template": "email_verification",
 "to": "joao@exemplo.com", "data": {"name": "João", "code": "042137", "expires_in_minutes": 15}}
```

- `202 {"status":"accepted"}` sai logo depois de reservar a chave em
  `veriditi.notifications_sent`; o SMTP roda depois da resposta. A resposta é a
  mesma para uma chave repetida, que **não** reenvia, esteja ela `sent`, `pending` (em
  andamento) ou `failed` (terminal na Sprint 1; o reenvio do código no auth gera uma
  chave nova);
- template desconhecido ou `data` inválido dão 422 no formato de validação do FastAPI
  (`unknown_template` traz a lista dos válidos no `msg`), sem ecoar o valor recebido;
  corpo acima de 16 KiB dá `413 payload_too_large`;
- no máximo 3 tentativas, com esperas de 1 s e 2 s; um 5xx do SMTP (destinatário
  recusado, credencial errada), um servidor sem STARTTLS ou SMTPUTF8 e um certificado
  inválido encerram na hora. O fim vira `notification.email.sent`
  ou `notification.email.failed` no monitoring, só com o template, o e-mail mascarado
  (`j***@exemplo.com`), a chave, o `message_id` ou o erro, sem o conteúdo.

Templates disponíveis (o `data` de cada um é validado em
[`catalog.py`](services/notification/src/notification_service/catalog.py)):

| Template | Quem manda | `data` |
| -------- | ---------- | ------ |
| `email_verification` | auth | `name`, `code` (6 dígitos em texto), `expires_in_minutes` |
| `welcome` | auth | `name` |
| `password_reset` | auth | `name`, `token`, `expires_in_minutes` |
| `password_changed` | auth | `name` |
| `mfa_code` | auth (#18) | `name`, `code`, `expires_in_minutes` |
| `payment_receipt` | payment, na confirmação do pagamento (REQ07) | `name`, `package`, `credits`, `amount_cents`, `paid_at`, `order_id` |
| `credits_low` | payment, quando um débito deixa o saldo baixo | `balance` |
| `capture_receipt` | capture (#29): assunto e texto próprios para gravação e captura de tela (REQ10, REQ11b) | `name` (opcional), `title`, `url`, `type`, `sha256`, `evidence_id`, `captured_at` |
| `capture_failed` | capture (#29) | `name` (opcional), `title`, `url`, `type`, `reason`, `refunded_credits` |

Valores vão em centavos e datas em UTC com fuso; o e-mail formata em reais e no horário de
Brasília. Os links dos e-mails são sempre montados pelo notification com o `WEB_URL` (o
`capture_receipt` recebe o `evidence_id`, não uma URL), e a URL capturada aparece como texto,
nunca como link. Todo e-mail tem o cabeçalho com a marca e o rodapé com o aviso de segurança
do `_layout.html` (HTML) e do `_footer.txt` (texto).

**Preview em dev.** Com `TEMPLATE_PREVIEW=true` (o `.env.example` liga; em produção fica
`false` e a rota responde 404), cada template renderiza com dados de exemplo:

```bash
docker compose exec notification python -c "import os, urllib.request as u; r = u.Request('http://127.0.0.1:8000/internal/templates/payment_receipt/preview?format=txt', headers={'X-Internal-Token': os.environ['INTERNAL_API_TOKEN']}); print(u.urlopen(r).read().decode())"
```

Sem `?format=txt`, a resposta é o HTML do e-mail. O `name` é obrigatório, mas não é recusado
pelo conteúdo: quebras de linha e caracteres de controle viram espaço, os espaços
repetidos colapsam e, se nada sobrar, a saudação vira "Olá!" em vez de 422 (que deixaria
a chave do auth sem e-mail). Só acima de 120 caracteres ele dá 422. Cada um fica em
`services/notification/src/notification_service/templates/<nome>/` com `subject.txt`,
`body.txt` e `body.html` (este estende o `_layout.html` e é escapado). Para acrescentar
um e-mail:

1. crie a pasta `templates/<nome>/` com os 3 arquivos;
2. crie o model do `data` em `catalog.py`, herdando de `TemplateData`;
3. acrescente o `TemplateSpec("<nome>", <Model>)` em `build_registry()`.

O caso de uso não muda. Um template registrado sem os 3 arquivos derruba a subida do
serviço, e um snapshot em `tests/snapshots/` fixa o corpo renderizado.

| Variável | Uso |
| -------- | --- |
| `SMTP_HOST`, `SMTP_PORT` | Só no `make dev` (padrão `localhost:1025`, o Mailpit publicado); o compose fixa `mailpit:1025` |
| `SMTP_USER`, `SMTP_PASSWORD` | Vazios no Mailpit; usuário sem senha impede a subida, e usuário sem `SMTP_USE_TLS` nem `SMTP_STARTTLS` também, exceto no SMTP local (`localhost`, `127.0.0.1`, `::1`, `mailpit`) |
| `SMTP_FROM` | Remetente, padrão `Veriditi <no-reply@veriditi.app>`; o domínio dele vai no `Message-ID` |
| `SMTP_STARTTLS` | `false` no Mailpit; `true` num provedor na porta 587 (#17) |
| `SMTP_USE_TLS` | TLS implícito, para um provedor na porta 465; excludente com o `SMTP_STARTTLS` |
| `SMTP_TIMEOUT_SECONDS` | Timeout total de cada tentativa (conexão, TLS, AUTH e envio juntos), padrão 10 (máximo 60); o `QUIT` depois da entrega tem um teto igual, fora dele. Acima de 10, suba o `stop_grace_period` do compose para pelo menos 4 × o valor + 16 s |
| `WEB_URL` | Base dos links `/verificar-email` e `/entrar` dos e-mails |

Em dev os e-mails chegam ao Mailpit, em http://localhost:8025. Para disparar um pelo
próprio container:

```bash
docker compose exec notification python -c "import json, os, urllib.request as u; r = u.Request('http://127.0.0.1:8000/internal/notifications', data=json.dumps({'idempotency_key': 'teste:welcome:1', 'template': 'welcome', 'to': 'teste@exemplo.com', 'data': {'name': 'Teste'}}).encode(), headers={'Content-Type': 'application/json', 'X-Internal-Token': os.environ['INTERNAL_API_TOKEN']}); print(u.urlopen(r).status)"
```

Troque a `idempotency_key` para enviar de novo. Um risco aceito na Sprint 1: se o
processo morrer entre a reserva e o fim do envio, a linha fica `pending` e a chave
fica bloqueada, porque o destinatário não é gravado. O `stop_grace_period: 65s` do
compose deixa o envio terminar num `docker compose stop` (pior caso de 56 s, com
4 × `SMTP_TIMEOUT_SECONDS`), e a conta e a consulta de detecção estão em
`docs/banco-de-dados.md` §5.4.

### MFA (verificação em duas etapas)

O RF04 exige um segundo fator ([ADR-009](docs/adr/0009-verificacao-em-multiplas-etapas.md)).
Com a senha certa, o `POST /api/auth/login` não devolve sessão para quem precisa de MFA:

| Situação | Resposta `200` do login | Próximo passo |
| --- | --- | --- |
| 1º acesso, sem TOTP (com `MFA_ENFORCED=true`) | `{"mfa_setup_required": true, "mfa_token": "..."}` | `totp/setup` e `totp/confirm` |
| TOTP ativo | `{"mfa_required": true, "mfa_token": "...", "methods": ["totp", "email", "recovery_code"]}` | `mfa/verify` |
| Sem TOTP e `MFA_ENFORCED=false` | o par `access_token`/`refresh_token` de sempre | — |

O `mfa_token` é um JWT de 5 minutos com `aud="mfa"`. O gateway só aceita `aud="veriditi"`,
então ele não abre nenhuma rota protegida: vai no corpo das rotas `/api/auth/mfa/*`.

```http
POST /api/auth/mfa/totp/setup    {"mfa_token": "..."}                    → {"secret", "otpauth_uri"}
POST /api/auth/mfa/totp/confirm  {"mfa_token": "...", "code": "123456"}  → tokens + 10 recovery_codes
POST /api/auth/mfa/email/send    {"mfa_token": "..."}                    → 202 (código no e-mail)
POST /api/auth/mfa/verify        {"mfa_token": "...", "method": "totp" | "email" | "recovery_code", "code": "..."}
```

- **TOTP** (app autenticador): 6 dígitos, passos de 30 s, tolera ±1 passo de relógio. O
  mesmo código não entra duas vezes. O segredo fica cifrado com a `MFA_ENCRYPTION_KEY`.
- **E-mail**: código de 6 dígitos (template `mfa_code`), 15 min de validade, um por minuto.
- **Recuperação**: 10 códigos `XXXX-XXXX` exibidos uma única vez no `totp/confirm`, de uso
  único, guardados só como HMAC.
- Cada código errado responde `400 invalid_mfa_code` com `attempts_remaining`; na 5ª falha o
  `mfa_token` deixa de valer (`401 mfa_locked`) e é preciso entrar de novo.
- O `GET /api/me` passa a trazer `mfa_enabled`, para a web mandar quem não configurou para
  a tela de configuração (#20).
- Auditoria: `auth.mfa.enabled`, `auth.mfa.succeeded`, `auth.mfa.failed`,
  `auth.mfa.recovery_code_used` e `auth.mfa.email_code_sent`.

**Na web** (#20): o login leva a `/mfa/configurar` (app, QR Code gerado no servidor, código
e os códigos de recuperação com "Baixar .txt") ou a `/mfa/verificar` (código do app, por
e-mail ou de recuperação). O `mfa_token` fica num cookie httpOnly de 5 minutos, nunca na URL.
Uma sessão sem MFA (aberta com `MFA_ENFORCED=false`) é mandada para `/mfa/configurar`
pelo layout da área logada, que usa `POST /api/me/mfa/totp/setup` e `/confirm`.

`MFA_ENFORCED=false` só serve para testar a API sem o 2º fator; quem já ativou o TOTP é
desafiado mesmo assim. No gateway mock da web (`npm run mock:gateway`), o segredo e o
código atual aparecem no console; `MOCK_MFA_ENFORCED=0` desliga o setup obrigatório.

### Créditos: débito e estorno

A captura (#29) consome créditos pelo payment, pela rede interna, com `X-Internal-Token`
(sem passar pelo gateway). A referência é o id da captura. A carteira é do tenant ativo da
requisição (conta pessoal ou organização, #108); `actor_user_id` é quem pediu a captura:

```http
POST /internal/credits/debit
{"tenant_id": 42, "actor_user_id": 42, "amount": 1, "reference_id": "<capture_id>", "notify_email": "ana@exemplo.com"}

POST /internal/credits/refund
{"tenant_id": 42, "reference_id": "<capture_id>"}
```

- Os dois respondem `200 {"entry": {...}, "balance": n, "replayed": bool}`. Repetir a
  referência devolve o mesmo movimento com `replayed: true` e não cobra nem devolve de novo.
- Débito sem saldo dá `402 insufficient_credits` e não lança nada; a mesma referência
  pode ser debitada depois de uma nova compra. Reusar a referência com outra pessoa ou
  outro valor dá `409 reference_conflict`. Estorno sem débito dá `404 debit_not_found`.
- O estorno devolve exatamente o valor do débito, uma vez só, e só acha débitos do mesmo
  tenant (a referência é única por tenant).
- Se o débito deixar o saldo em 1 crédito ou menos (`credits_low_threshold` do payment) e vier o
  `notify_email` (o `X-User-Email` que a captura recebe do gateway), sai o e-mail
  `credits_low`, uma vez por captura.
- Auditoria: `payment.credits.debited` (sucesso ou falha por saldo) e
  `payment.credits.refunded`.

Saldo e extrato (`credits:view`) valem para qualquer membro; compra, detalhe e confirmação de
pedido exigem `credits:purchase` (só `admin`, senão `403 forbidden`). Pedido de outro tenant dá
`404`. O pedido pago no contexto de uma organização credita a carteira dela, e o extrato mostra
`actor_user_id` (quem agiu) em cada movimento.

O extrato (`GET /api/credits/statement`) pagina por cursor: `?limit=` (1–100, padrão 50)
e `?cursor=` com o `next_cursor` da página anterior, que vem `null` na última.

### Captura de provas

O usuário pede a captura pelo gateway; o serviço `capture` (#29) debita os créditos,
grava a captura `queued` e enfileira o job em `capture:jobs` (Redis, com arq), e responde
`202` na hora. O `capture-worker` (mesmo código, outro entrypoint) executa o job, entrega
os arquivos ao `storage` e avisa por e-mail.

```http
POST /api/captures
Idempotency-Key: <8 a 80 caracteres>
{"type": "screenshot" | "video", "title": "Título do registro", "url": "https://...", "notes": "opcional", "device": "desktop" | "mobile", "duration_seconds": 30}
```

- **SSRF:** só endereços `http`/`https` da internet pública. Loopback, redes privadas,
  link-local (inclusive os metadados de nuvem em `169.254.169.254`), usuário e senha na URL
  ou um nome que resolve para qualquer IP interno dão `422 blocked_url`. O worker confere
  de novo antes de abrir o site, porque o DNS pode mudar entre o pedido e a captura.
- **Créditos:** 1 por captura de tela e 3 por vídeo (`CAPTURE_PRICE_SCREENSHOT` e
  `CAPTURE_PRICE_VIDEO`); `GET /api/captures/prices` informa os valores. Sem saldo, `402`
  e nada é gravado. Se a fila estiver fora, a captura vira `failed` (`queue_unavailable`) e
  o débito volta.
- **Status:** `queued → processing → storing → completed | failed`, em
  `GET /api/captures/{id}` (o acompanhamento da web consulta aqui) e `GET /api/captures`.
  A mesma `Idempotency-Key` com o mesmo pedido devolve a mesma captura sem cobrar de novo.
- **Tentativas:** até 2, com tempo máximo de 60 s (tela) e 180 s (vídeo). Na falha
  definitiva a captura fica `failed` com o `error_code`, os créditos voltam e sai o e-mail
  `capture_failed`. Concluída, ela guarda o `evidence_id` e o hash da prova, e sai o
  `capture_receipt`.
- **Tenant (#109):** a captura é do tenant ativo e debita a carteira dele. Pedir exige
  `evidence:create`; listar e abrir, `evidence:view`, e a lista traz as capturas de todos
  os membros, com `created_by_user_id`. Captura de outro tenant dá `404`.
- **Worker parado** (`docker compose stop capture-worker`): a API continua aceitando
  pedidos, que ficam `queued` no Redis (com AOF) até ele voltar.
- Auditoria: `capture.capture.requested`, `.started`, `.completed` e `.failed`.

**Captura de tela** (#30, RF13): Chromium headless do Playwright, um navegador por worker
e um contexto novo por captura (cookies isolados).

- PNG da página inteira e o HTML do DOM, entregues ao storage como arquivos da mesma prova.
- Viewport 1366×768, ou `"device": "mobile"` no pedido para emular um celular (Pixel 7).
- Espera a rede ficar ociosa (até 30 s), rola a página até o fim para carregar o *lazy
  loading* e aguarda 2 s. Banners de cookies não são clicados: a prova mostra a página
  como ela é.
- O manifest (`details`) leva a URL final depois dos redirecionamentos, o status HTTP, o
  título, o IP do servidor, o certificado TLS (emissor, assunto, validade), o viewport e as
  requisições da página (até 200). O IP de saída vem de `CAPTURE_EGRESS_IP`; vazio, é o da
  interface do worker, que atrás de NAT não é o público.
- **Limitação:** páginas que exigem login (redes sociais, por exemplo) não são capturadas.
  Um redirecionamento para tela de login, ou uma resposta 401, termina com
  `error_code = "auth_required"` e os créditos voltam. Páginas de erro (404, 500) são
  capturadas como estão.

O worker roda na imagem `veriditi-capture-worker` (estágio `worker` do Dockerfile do
capture, com o Chromium); a API fica na imagem enxuta. Para o `make dev-worker`, instale o
navegador uma vez com `uv run playwright install --only-shell chromium`.

**Gravação de vídeo** (#31, RF14): o Playwright grava a navegação em WebM 1280×720 (ou no
tamanho do celular emulado). O roteiro é fixo, para a prova ser reproduzível:

1. abre a URL e espera carregar (rede ociosa até 10 s);
2. rola até o fim em velocidade constante e volta ao topo;
3. fica parado até completar `duration_seconds` (10 a 60 s, padrão 30; só vale para vídeo).

Uma faixa no rodapé mostra `Veriditi | <URL> | <data e hora UTC>` durante toda a gravação;
ela é tirada do HTML antes de salvá-lo. No fim saem também uma imagem de capa (o que está na
tela) e o HTML, e o manifest leva a duração pedida, os segundos gravados (um pouco acima, pela
capa e pelo fechamento do vídeo), o tamanho em bytes e os mesmos metadados da captura de
tela. Vídeo acima de `MAX_VIDEO_MB` (100) termina com `error_code = "video_too_large"` e
estorno.

```bash
make dev s=capture   # API na 8006
make dev-worker      # worker, com o Redis do compose (make up ou docker compose up -d redis)
```

#### Captura interativa

Em **Minhas provas → Novo registro → Captura interativa**, informe a URL inicial, abra o site
e compartilhe a aba pelo seletor do navegador. Você pode navegar, tirar prints em PNG
e gravar vídeos WebM de até 60 segundos sem áudio. O registro aceita arquivos de até
16 MiB e cobra créditos ao salvar cada mídia na conta ativa.

A página precisa ser servida por HTTPS fora do ambiente local. Use um navegador desktop
compatível com compartilhamento de aba e gravação WebM. Em navegadores com suporte a
Document Picture-in-Picture, os controles podem flutuar sobre a navegação.
A [ADR 032](docs/adr/0032-captura-interativa.md) descreve a origem e o armazenamento das mídias.

### Armazenamento das provas

A captura (#29) entrega os arquivos de uma prova ao `storage` pela rede interna, com
`X-Internal-Token`; essa gravação não tem rota no gateway. O corpo é `multipart/form-data`, lido em
streaming, nesta ordem:

1. `metadata`: JSON com `capture_id`, `user_id`, `url`, `started_at`, `finished_at`
   (com fuso), `user_agent` e `egress_ip`;
2. um arquivo por tipo: `screenshot` (PNG, JPEG ou WebP), `video` (WebM ou MP4) e/ou
   `html`. Cada parte pode trazer o header `X-Content-SHA256` com o hash que a captura calculou.

```http
POST /internal/evidences
Content-Type: multipart/form-data; boundary=...
```

- O SHA-256 é calculado em blocos de 1 MiB enquanto as partes de 8 MiB
  (`UPLOAD_PART_BYTES`) sobem ao MinIO; nem o vídeo inteiro fica em memória nem em disco.
  O teto por arquivo é `MAX_EVIDENCE_FILE_BYTES` (2 GiB; acima disso, `413 file_too_large`).
- Os arquivos só viram objeto depois que todos chegaram com o hash conferido. Um
  `X-Content-SHA256` divergente dá `422 hash_mismatch`, aborta os envios e nada fica no
  bucket (com o Object Lock, objeto gravado não sai mais).
- O storage gera o `manifest.json` (URL, horários, user-agent, IP de saída, versão do
  sistema e o SHA-256, o tamanho e o tipo de cada arquivo) e o grava ao lado dos arquivos.
  O SHA-256 dele é o **hash da prova**. A serialização é canônica
  (`json.dumps(sort_keys=True, separators=(",", ":"))`): quem baixar o manifest recalcula
  o mesmo hash com `sha256sum manifest.json`.
- Resposta `201` com `evidence_id`, `manifest_sha256`, `retention_until` (fim do Object
  Lock) e, por arquivo, `sha256`, `size_bytes`, `content_type` e `version_id`. Uma segunda
  prova para a mesma captura dá `409 evidence_exists`; MinIO fora do ar, `503`.
- Auditoria: `storage.evidence.stored` com os hashes, ou com `outcome=failure` e
  `reason=hash_mismatch`.

As chaves no bucket seguem `tenants/{tenant_id}/{capture_id}/{tipo}.{ext}` e
`tenants/{tenant_id}/{capture_id}/manifest.json` (#109; as provas antigas ficam em
`{user_id}/…`, que é o tenant pessoal). O `metadata` leva `tenant_id` e `created_by_user_id`,
que também entram no manifest; o modelo está em
[`docs/banco-de-dados.md`](docs/banco-de-dados.md) §5.10.

**Consulta no tenant ativo** (#28, RF16, RF26), pelo gateway, com sessão e `evidence:view`.
Todos os membros veem as provas do tenant; a de outro tenant responde igual à inexistente
(`404 evidence_not_found`):

| Rota | O que devolve |
| --- | --- |
| `GET /api/evidences?cursor=&kind=&limit=` | Provas do tenant, mais recentes primeiro: título, URL, início, fim, tipos, hash da prova e `created_by_user_id` (REQ12) |
| `GET /api/evidences/{id}` | Detalhe com o número de imagens e vídeos, o autor (`created_by_user_id`; `owner_email` só para o próprio autor, senão `null`), os hashes e o fim da retenção (REQ13) |
| `GET /api/evidences/{id}/download?file=screenshot\|video\|html\|manifest` | O arquivo, com `X-Content-SHA256` e `Content-Disposition` |
| `GET /api/evidences/{id}/report` | PDF do registro com o CPF mascarado, restrito ao autor no tenant ativo. O header `X-Content-SHA256` traz o hash do PDF. |
| `GET /api/evidences/{id}/package` | `.zip` com os arquivos verificados, manifesto, README, linha do tempo, `relatorio.pdf` e `relatorio.pdf.sha256` |
| `GET /api/evidences/{id}/audit` | Linha do tempo da prova, da trilha de auditoria (#34) |

O ZIP compartilhado na organização inclui uma versão técnica do relatório com o ID do autor.
O ZIP solicitado pelo próprio autor inclui nome e CPF mascarado quando o Auth está disponível.
Use `sha256sum -c relatorio.pdf.sha256` no diretório extraído para conferir o PDF do pacote.

Todo arquivo é lido do bucket para um temporário enquanto o SHA-256 é recalculado. Só com
o hash igual ao do banco algo é entregue; diferente, a resposta é
`409 integrity_violation`, a auditoria registra `storage.evidence.integrity_violation`
com `severity=critical`, e nenhum byte sai. A leitura usa o `version_id` gravado, então
uma versão nova com a mesma chave não substitui a prova.

**Verificação pública** (RF17): `POST /api/verify`, sem login e com limite de 30 por IP por
minuto. Aceita JSON `{"sha256": "..."}` (o que a tela `/verificar` manda, com o hash
calculado no navegador) ou o próprio arquivo em `application/octet-stream`, até 200 MB, só
nessa rota. Responde `{"found": true, "registered_at": "...", "kind": "screenshot"}` ou
`{"found": false}`, sem dono, conteúdo nem id da prova. O hash da prova (do `manifest.json`)
também é encontrado, com `kind: "manifest"`.

Auditoria: `storage.evidence.viewed`, `storage.evidence.downloaded` (`file` = tipo ou
`package`) e `storage.verify.requested` (`found` e `method`).

### API Gateway

Porta única da web para o backend (RF21, [ADR-018](docs/adr/0018-api-gateway-como-servico-fastapi.md)).
Para cada `/api/...`, em ordem: recusa caminho inseguro (`%`, `//`, barra final,
`.`/`..`) com 404, casa a rota na tabela (404/405), aplica o rate limit, valida o
JWT nas rotas protegidas e repassa ao upstream em streaming. `/docs` e
`/openapi.json` não existem; o notification não tem rota, e do monitoring só o histórico
do próprio usuário (`/api/audit/me`). O `/health/ready` não agrega o monitoring, o
storage nem o capture: com um deles fora, só o histórico, as provas ou as novas capturas
ficam indisponíveis.

**Rotas** (`services/gateway/src/gateway_service/routes.py`). O gateway tira o
`/api`: `/api/me` chega ao auth como `/me`.

| Rota | Métodos | Acesso | Limite |
| ---- | ------- | ------ | ------ |
| `/api/auth/register` | POST | pública | 10 de rajada por IP, 1 a cada 6 s |
| `/api/auth/verify-email` | POST | pública | — (o auth limita a 5 tentativas por código) |
| `/api/auth/verify-email/resend` | POST | pública | 10 por IP, bucket separado do cadastro |
| `/api/auth/login` | POST | pública | 5 de rajada por IP + e-mail, 1 a cada 12 s |
| `/api/auth/refresh` | POST | pública | — |
| `/api/auth/mfa/totp/setup`, `/api/auth/mfa/totp/confirm`, `/api/auth/mfa/verify` | POST | pública (`mfa_token` no corpo) | 20 por IP por minuto; o auth trava o `mfa_token` na 5ª falha |
| `/api/auth/mfa/email/send` | POST | pública (`mfa_token` no corpo) | 5 por IP por minuto, mais o cooldown de 60 s do auth |
| `/api/me/mfa/totp/setup`, `/api/me/mfa/totp/confirm` | POST | protegida | 20 por IP por minuto |
| `/api/auth/password/forgot` | POST | pública | 10 por IP e 3 por e-mail (qualquer IP), por hora; o de IP vem antes e conta também o pedido que o de e-mail nega |
| `/api/auth/password/reset` | POST | pública | 10 por IP por hora |
| `/api/auth/logout` | POST | protegida | — |
| `/api/auth/context` | POST | protegida | 30 por IP por minuto (troca de contexto, #105) |
| `/api/me` | GET, PATCH | protegida | — |
| `/api/organizations` (e `/{id}/members`, `/{id}/members/{user_id}`, `/{id}/leave`) | GET (prefixo) | protegida | — (upstream auth, #106) |
| as mesmas | POST, PATCH, DELETE (prefixo) | protegida | 30 por IP por minuto, num bucket só para todas |
| `/api/audit/me` | GET | protegida | — (upstream monitoring, #34) |
| `/api/audit/tenant` | GET | protegida | — (upstream monitoring, #110; só `admin` do tenant ativo) |
| `/api/evidences` (e `/{id}`, `/download`, `/package`, `/audit`, `/report`) | GET | protegida | — (upstream storage, #28) |
| `/api/verify` | POST | pública | 30 por IP por minuto; corpo até 200 MB só aqui |
| `/api/captures` (e `/{id}`, `/prices`) | GET, POST | protegida | 60 por IP por minuto; repassa o `Idempotency-Key` |
| `/api/me/password` | POST | protegida | — |
| `/api/packages` | GET | pública | — (catálogo da D2, upstream payment) |
| `/api/orders`, `/api/orders/{id}`, `/api/orders/{id}/simulate-payment` | POST, GET (prefixo) | protegida | 10 por IP por minuto; repassa o `Idempotency-Key` |
| `/api/credits/balance`, `/api/credits/statement` | GET (prefixo) | protegida | — |

Uma rota nova é uma linha nova em `ROUTES` (`Route(path, upstream,
upstream_path, public=..., methods=..., rate_limits=(...))`); a tabela é validada
na subida (duplicata, upstream desconhecido, caminho inseguro, método
inválido). O casamento é exato; `prefix=True` casa também `path/...`, como em
`/api/orders/{id}`. Um upstream novo entra em `Settings.upstreams` e
passa a ser agregado no `/health/ready`.

O prefixo de `/api/organizations` repassa **qualquer** sufixo ao auth: uma rota nova sob
`/organizations` no auth já nasce exposta na internet. É o único prefixo para o auth, e o
`services/auth/tests/test_gateway_contract.py` falha se aparecer outro.

**JWT.** Só RS256 com `JWT_PUBLIC_KEY`, exigindo `exp`, `iat`, `iss`
(`JWT_ISSUER`), `aud` (`JWT_AUDIENCE`) e `sub`, com `JWT_LEEWAY_SECONDS` (10 s).
Qualquer falha dá `401 unauthorized` + `WWW-Authenticate: Bearer`; o motivo vai
só para o log `jwt_rejected`.

As claims `tid` (número inteiro) e `trole` (`admin` ou `member`) dizem o tenant ativo, com a
mesma regra de consistência dos serviços (`build_tenant_context`). Um token **sem nenhuma das
duas** (emitido antes da #105) vale como conta pessoal: `tenant_id = sub`, `admin`. Só uma delas,
`null`, tipo errado, papel desconhecido, tenant pessoal alheio ou `sub` a partir de 10^15 dão 401.

**Contexto ativo (#105).** O login abre a sessão na conta pessoal. Para trocar,
`POST /api/auth/context` com `{"organization_id": <id>, "refresh_token": "<token>"}` (o próprio
id do usuário volta à conta pessoal) responde `{access_token, token_type, expires_in}`. O
`refresh_token` é obrigatório (sem ele, `422`): precisa ser da pessoa, da mesma sessão do access
token (`sid`), estar vivo e no prazo, senão `401` igual para qualquer falha; ele não é rotacionado,
então quem só tem o access token não o renova. Os refreshes seguintes ficam no tenant escolhido,
com o papel atual do vínculo. Sem vínculo → `403 not_a_member`; sessão encerrada → `401`. Não chame
o refresh e a troca ao mesmo tempo: depois que o refresh rotaciona, a troca com o token antigo dá
`401`. Quem é removido da organização recebe `401` no
próximo refresh daquela sessão. O `GET /api/me` traz `active_tenant` (`id`, `kind`, `role`) e
`organizations`. O access token anterior vale até expirar (900 s).

**Headers.** Do cliente só passam `Accept`, `Accept-Language`, `Content-Type`,
`User-Agent`, `If-*` e `Range`, mais os que a rota declara em `extra_request_headers`
(o `Idempotency-Key` dos pedidos); o resto cai, inclusive `Authorization`, `Cookie`,
`X-Forwarded-*`, `Forwarded`, `X-Real-IP` e `X-Refresh-Token`. O gateway sempre
injeta `X-Internal-Token`, `X-Request-ID` e `X-Forwarded-For` (um único IP, o
real) e, nas rotas protegidas, `X-User-Id`, `X-User-Email`, `X-Session-Id`, `X-Tenant-Id` e
`X-Tenant-Role`.
O `X-Session-Id` vem da claim `sid` (o `family_id` da sessão, que o auth emite) e
só vai quando a claim existe; o `get_current_user` do auth o lê, por exemplo para
a troca de senha encerrar as outras sessões e manter a atual. `X-User-Email` vai em UTF-8: um upstream
Starlette lê em latin-1, então quem precisar do e-mail Unicode faz
`value.encode("latin-1").decode()`.

**Contexto do tenant (#102).** Os serviços leem o usuário e o tenant com `CurrentUserDep` ou
`require_permission` de [`veriditi_common.security`](libs/python/common/src/veriditi_common/security.py),
sempre **depois** do token interno. Os headers `X-Tenant-*` estão em `INTERNAL_HEADERS`: o gateway
os apaga do cliente e da resposta e, nas rotas protegidas, injeta os do token verificado (#106).

| Header | Origem | Formato | Ausente | Inválido |
|---|---|---|---|---|
| `X-Internal-Token` | segredo do gateway | string | 401 | 401 |
| `X-User-Id` | claim `sub` | BIGINT > 0, abaixo de 10^15 | 401 | 401 |
| `X-Tenant-Id` | claim `tid`, ou `sub` sem as claims | BIGINT > 0; < 10^15 pessoal (= `X-User-Id`), >= 10^15 organização | 401 | 401 |
| `X-Tenant-Role` | claim `trole`, ou `admin` sem as claims | `admin` \| `member` (case-sensitive) | 401 | 401 |

Falta de um ou dos dois headers, papel desconhecido, tenant pessoal de outro usuário ou tenant
pessoal com `member` dão 401. O log `tenant_context_rejected` leva só o motivo. A regra é
`build_tenant_context`, em [`tenancy.py`](libs/python/common/src/veriditi_common/tenancy.py), que o
gateway também usa nas claims. Pelo mapeamento acima, esse 401 chega à web como
`502 upstream_auth_failed`, porque header inconsistente é erro de configuração da pilha.

**Ordem de deploy (#106):** suba o **gateway antes** dos serviços. Um serviço novo atrás do
gateway antigo não recebe `X-Tenant-*` e recusa toda rota com usuário (a web vê
`502 upstream_auth_failed`, e o log do serviço traz `reason=missing_headers`) até o gateway ser
trocado. O gateway novo com serviços antigos funciona. No compose o gateway depende dos serviços,
então o `make up` os troca primeiro; para inverter a ordem, rode antes
`docker compose up -d --build --no-deps gateway`.

A matriz papel → permissão fica num lugar só (ADR-026), `ROLE_PERMISSIONS` em `tenancy.py`:

| Permissão | `admin` | `member` |
|---|:-:|:-:|
| `members:manage` | sim | não |
| `credits:purchase` | sim | não |
| `credits:view` | sim | sim |
| `evidence:create` | sim | sim |
| `evidence:view` | sim | sim |

**O serviço checa permissão, nunca o papel:**
`Depends(require_permission(Permission.EVIDENCE_CREATE))` dá 401 antes (token, usuário ou tenant
inválidos) e 403 `forbidden` depois. Um nome de permissão errado falha na importação. Num tenant de
organização a lib não consulta banco: confia na claim que o auth emitiu conferindo o vínculo (#105).
Um id de organização inexistente deve virar 404/403 no serviço. **Risco conhecido:** o token interno
é um só para todos os serviços, então quem o tem forja qualquer usuário, tenant ou papel. A
alternativa é mTLS ou um token por serviço, fora do escopo da #102.

**IP real.** O `X-Forwarded-For` só vale quando a conexão vem de um proxy em
`TRUSTED_PROXIES` (CIDRs separados por vírgula), lido da direita para a
esquerda. Vazio (padrão do `make dev`): o XFF é ignorado. No compose, o padrão
são as faixas privadas da rede do Docker, porque a web (BFF) é quem chama o
gateway e repassa o XFF que recebeu. Isso só é confiável porque, no compose, web
e gateway escutam só no loopback do host: ninguém de fora fala com eles.

Fora do Docker essa garantia não existe: o `next dev` do `make dev-web` escuta em
`0.0.0.0` e repassa o `X-Forwarded-For` do cliente. Com `TRUSTED_PROXIES=127.0.0.1`,
uma máquina da LAN chamaria `http://<host>:3000` com um XFF forjado e o gateway
adotaria esse IP. No `make dev`, deixe `TRUSTED_PROXIES` vazio (o gateway usa o IP
da conexão) ou suba a web presa ao loopback
(`npm run dev -w @veriditi/web -- -H 127.0.0.1`) antes de confiar em `127.0.0.1`.

Em
produção, a borda (Caddy, #17) precisa **sobrescrever** o `X-Forwarded-For` com
o IP da conexão, nunca anexar ao que o cliente mandou, senão o valor forjado
chega intacto ao gateway através da web. O uvicorn roda com `--no-proxy-headers`
para não decidir isso antes.

**Rate limit.** Token bucket em memória por processo (`InMemoryTokenBucket`):
uma ficha por tentativa, consumida antes de chamar o upstream; o `429
rate_limited` traz `Retry-After` em segundos. Reiniciar o gateway zera os
limites; a Sprint 2 troca por Redis atrás da mesma porta `RateLimiter`.

**Erros de upstream.** `503 upstream_unavailable` (conexão recusada, DNS,
conexão caída), `504 upstream_timeout` (`UPSTREAM_TIMEOUT_SECONDS`, 5 s) e
`502 upstream_auth_failed` quando o upstream responde `401` com
`code: "unauthorized"`. Esse código é reservado para o token interno recusado
(configuração errada, não sessão expirada); um 401 legítimo de sessão, como
uma sessão revogada, precisa de outro código (ex.: `session_revoked`) para
chegar à web sem tradução. As demais respostas do upstream passam intactas.

**CORS e corpo.** CORS só para a origem do `WEB_URL`, sem credenciais. Corpo
acima de `MAX_BODY_BYTES` (1 MiB) dá 413; o do login, acima de 16 KiB.

### Web sem o backend (gateway mock)

O gateway real só responde às rotas de auth quando o auth com os endpoints
(#7–#10) estiver no ar. Para desenvolver a web sem ele, há um mock em memória
que implementa os contratos da Sprint 1 (cadastro, verificação, login, refresh,
logout e perfil):

```bash
npm run mock:gateway   # terminal 1 — http://localhost:8080 (códigos de verificação aparecem no console)
npm run dev:web        # terminal 2 — http://localhost:3000 (usa GATEWAY_URL, padrão http://localhost:8080)
```

`MOCK_ACCESS_TTL_S=20 npm run mock:gateway` encurta o access token para testar a renovação de sessão.

O mock usa a mesma porta 8080 do gateway do compose: pare o stack (`make down`) antes de rodá-lo.
