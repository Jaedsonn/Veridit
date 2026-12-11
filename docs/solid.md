# Princípios SOLID e Alinhamento Arquitetural (SBA) no Veriditi

Este documento descreve onde e por que cada um dos cinco princípios **SOLID**, o **PEP 8 (Python Style Guide)** e as boas práticas de Engenharia de Software foram aplicados no **Veriditi** em seu estado final de entrega (~90% dos requisitos implementados), cobrindo todos os serviços de back-end (`services/auth`, `services/gateway`, `services/payment`, `services/notification`, `services/capture`, `services/storage` e `services/monitoring`), a biblioteca compartilhada (`libs/python/common`) e a aplicação Web (`apps/web`), em estrita conformidade com a **Arquitetura Baseada em Serviços (Service-Based Architecture — SBA)** do projeto.

A partir da [ADR-026](adr/0026-bancos-de-dados-com-organizacoes.md), o projeto passou a operar sob **governança arquitetural autônoma** da equipe de desenvolvimento — as [ADRs 026](adr/0026-bancos-de-dados-com-organizacoes.md), [027](adr/0027-adicao-organizacoes-banco-de-dados.md) e [028](adr/0028-justificativa-ausencia-do-novo-requisito-4.md) foram concebidas e redigidas integralmente por humanos, sem uso de Inteligência Artificial e sem obrigatoriedade de aceite da equipe arquiteta inicial. Os links de código apontam para `arquivo#Lnn`, refletindo o código final desta branch, e cada princípio traz `"Sem isso:"` explicando o impacto da sua ausência.

---

## 1. Alinhamento com a Arquitetura Baseada em Serviços (SBA)

O Veriditi adota o estilo arquitetural **Service-Based Architecture (SBA) / Arquitetura Baseada em Serviços** ([ADR-005](adr/0005-arquitetura-baseada-em-servicos.md)), estruturado em torno dos seguintes elementos:

### 1.1 Top 4 Características Arquiteturais
1. **Segurança**
2. **Confiabilidade**
3. **Auditabilidade**
4. **Recuperabilidade**

### 1.2 Componentes da Arquitetura (SBA) e Estado de Entrega (~90%)
- **API Gateway (`API Getaway`, `services/gateway`)**: ponto único de entrada HTTP para a aplicação Web (`apps/web`, padrão BFF da [ADR-017](adr/0017-aplicacao-web-nextjs-com-bff.md)), responsável pela validação centralizada de JWT `RS256` (incluindo *claims* `tid` e `trole`), roteamento declarativo, remoção anti-spoofing de cabeçalhos e propagação de contexto (`X-Request-ID`, `X-User-Id`, `X-User-Email`, `X-Session-Id`, `X-Tenant-Id`, `X-Tenant-Role`, `X-Internal-Token`). O *rate limiting* opera com `InMemoryTokenBucket`; o adaptador distribuído em Redis (**#63**) permaneceu entre os ~10% pendentes.
- **Serviço de Automação (Autenticação — `services/auth`)**: gestão de identidade, cadastro (`RF01`, `RF22` com CPF cifrado em AES-256-GCM e índice HMAC-SHA256), verificação de e-mail (`RF02`), sessão JWT `RS256` com rotação de refresh token e detecção de reuso (`RF03`), MFA obrigatório com TOTP, e-mail e códigos de recuperação (`RF04`), recuperação de conta por link (`RF05`), perfil e troca de senha (`RF06`), inscrições na OAB com conferência manual por operador via CLI (`#64`, [ADR-030](adr/0030-verificacao-da-oab.md)) e gestão multi-tenant de organizações, membros e troca de contexto ativo (`RF23`, `RF24`, [ADR-026](adr/0026-bancos-de-dados-com-organizacoes.md)). Permanecem como evoluções futuras a resposta anti-enumeração no cadastro (**#61**), a rotação das chaves de CPF (**#62**) e o painel web/reconferência periódica da OAB ([ADR-030](adr/0030-verificacao-da-oab.md)).
- **Serviço de Pagamento (`services/payment`)**: catálogo de pacotes de créditos (`RF07`), dois caminhos de pagamento ([ADR-029](adr/0029-dois-caminhos-de-pagamento-req06.md) — PIX transparente na plataforma e redirecionamento via Checkout Pro do Mercado Pago, `#23` e `#115`), webhook assinado HMAC com fila durável `payment_webhook_events` e reconciliador periódico (`RF09`), carteira e razão contábil (*ledger*) escopadas por `tenant_id` (`RF10`, `RF25`, `#24`, `#107`, `#108`) e registro atômico de eventos financeiros via Outbox na mesma transação (`ADR-031`).
- **Serviço de Notificações (`services/notification`)**: disparo transacional de e-mails (`RF11`, `#6` e `#33`) nos 10 templates do catálogo (`email_verification`, `welcome`, `password_reset`, `password_changed`, `credits_low`, `mfa_code`, `payment_receipt`, `capture_receipt`, `capture_failed`, `audit_anchor`), com idempotência (`notifications_sent`), até 3 retentativas com *backoff* exponencial e consumo assíncrono via Redis Streams (`events.notifications`, [ADR-031](adr/0031-outbox-e-redis-streams.md)).
- **Serviço de Captura (`services/capture`)**: automação do isolamento e coleta de provas digitais (`RF12`–`RF14`, `#29`–`#31`) via fila `capture:jobs` (Redis/`arq`) e `capture-worker` com Chromium/Playwright (captura de tela inteira e gravação WebM com relógio UTC e rolagem constante), proteção SSRF (`DnsUrlGuard`), saga de débito/estorno automático de créditos e suporte à **captura interativa de aba** (`POST /captures/interactive`, [ADR-032](adr/0032-captura-interativa.md)).
- **Serviço de Armazenamento (`services/storage`)**: preservação imutável de evidências no MinIO com Object Lock `COMPLIANCE` (`RF15`, `#26` e `#27`), cálculo de SHA-256 em *streaming* e `manifest.json` canônico, prefixos isolados por tenant (`tenants/{tenant_id}/`), download verificado, pacote `.zip` com linha do tempo e relatório PDF acompanhado de hash SHA-256 de integridade (calculado por `EvidenceQueries._generate_report()` sobre o arquivo comum gerado por `render_report()`, sem assinatura criptográfica por chave privada ou certificado) e com CPF mascarado para o autor (`RF16`, `RF27`, `#28` e `#117`), além da verificação pública de integridade por hash ou arquivo (`RF17`).
- **Serviço de Monitoramento (`services/monitoring`)**: ingestão e preservação *append-only* de eventos de auditoria (`RF18`, `#5`) em banco dedicado (`veriditi_logs`), com cadeia criptográfica de hashes (`prev_hash` + `SHA-256`, `VerifyChain` e âncora diária em `#34`), consumo assíncrono via Redis Streams (`events.audit`, `#37`) e consultas da trilha pessoal e organizacional (`GET /audit/me` e `GET /audit/tenant`, `RF20`, `#110`). **Pendência (~10%):** o job de limpeza e retenção de `operational_logs` (`RF19`, **#35**) não foi implementado, assim como a suíte transversal automatizada de isolamento entre tenants (**#113**), os testes E2E em Playwright/carga (**#38**) e a publicação em VM (**#17**).

### 1.3 Táticas Arquiteturais Mapeadas no Código
- **Segurança**:
  - *Verificação de Email*: implementada em [`VerifyEmail`](../services/auth/src/auth_service/use_cases/verify_email.py#L40) e [`VerificationCodeService`](../services/auth/src/auth_service/domain/verification_code.py#L9) com códigos CSPRNG de 6 dígitos e HMAC-SHA256 com *pepper*.
  - *Recuperação de Conta por EMail*: link de uso único com SHA-256 do token em [`RequestPasswordReset`](../services/auth/src/auth_service/use_cases/password_reset.py#L34), [`ResetPassword`](../services/auth/src/auth_service/use_cases/password_reset.py#L115) e [`ResetTokenService`](../services/auth/src/auth_service/domain/reset_token.py#L14) (#19).
  - *Verificação em Duas Etapas*: login em duas etapas com TOTP, código por e-mail e códigos de recuperação em [`VerifyMfa`](../services/auth/src/auth_service/use_cases/mfa.py#L538) (#18), devolvido pelo resultado polimórfico `LoginResult` ([`entities.py`](../services/auth/src/auth_service/domain/entities.py#L193)).
  - *Proteção de Dados Pessoais, Isolamento Multi-Tenant e SSRF*: cifragem AES-256-GCM e índice cego HMAC do CPF em [`AesGcmCpfProtector`](../services/auth/src/auth_service/adapters/cpf_protector.py#L23) ([ADR-024](adr/0024-cifragem-do-cpf.md)); validação uniforme de contexto e matriz de permissões em [`build_tenant_context`](../libs/python/common/src/veriditi_common/tenancy.py#L83) e [`require_permission`](../libs/python/common/src/veriditi_common/security.py#L134); remoção anti-spoofing de cabeçalhos em [`upstream_headers`](../services/gateway/src/gateway_service/adapters/reverse_proxy.py#L116); e dupla verificação de IPs públicos contra SSRF e *DNS rebinding* em [`DnsUrlGuard`](../services/capture/src/capture_service/adapters/url_guard.py#L35).
- **Confiabilidade**:
  - *Arquitetura Baseada em Serviços*: evolução da comunicação *fire-and-forget* ([ADR-016](adr/0016-comunicacao-interna-http-fire-and-forget.md)) para **Outbox transacional e Redis Streams** ([ADR-031](adr/0031-outbox-e-redis-streams.md), `#37`), implementados em [`OutboxAuditLogger`](../libs/python/common/src/veriditi_common/outbox.py#L80), [`OutboxNotifier`](../libs/python/common/src/veriditi_common/outbox.py#L104), [`OutboxRelay`](../libs/python/common/src/veriditi_common/outbox.py#L148) e [`StreamConsumer`](../libs/python/common/src/veriditi_common/streams.py#L42) (com DLQ e fallback automático para [`HttpAuditLogger`](../libs/python/common/src/veriditi_common/audit.py#L201) e [`HttpNotifier`](../libs/python/common/src/veriditi_common/notifications.py#L52)).
  - *Divisão do Banco de Dados*: segregação de posse e privilégios mínimos por serviço ([`grant_table_privileges`](../libs/python/common/src/veriditi_common/migrations.py#L78), [`create_outbox_table`](../libs/python/common/src/veriditi_common/migrations.py#L110) e [`docs/banco-de-dados.md`](banco-de-dados.md)) e particionamento `PARTITION BY HASH(tenant_id) PARTITIONS 8` ([`partition_clause`](../libs/python/common/src/veriditi_common/tenant_partitioning.py#L38), [ADR-027](adr/0027-adicao-organizacoes-banco-de-dados.md)), mantendo uma única implantação em nuvem controlada pela plataforma ([ADR-028](adr/0028-justificativa-ausencia-do-novo-requisito-4.md)).
- **Recuperabilidade**:
  - *Geração de Logs Estruturados*: logs JSON padronizados via `structlog` com correlação por `request_id` ([`configure_logging`](../libs/python/common/src/veriditi_common/logging.py#L288)).
  - *Divisão dos Bancos de Dados*: separação entre o Banco Central (`veriditi`), o Log Storage (`veriditi_logs`), o Redis (fila `capture:jobs` e streams) e o Object Storage MinIO (`evidences` com Object Lock `COMPLIANCE` e espelhamento via `make backup-evidences`).
  - *Arquitetura Baseada em Serviços*: desacoplamento entre componentes de domínio com estados independentes e migrações próprias por serviço (`alembic_version_*`).
- **Auditabilidade**:
  - *Confirmação da Integridade das Provas Por Hash*: SHA-256 calculado em *streaming*, manifest canônico em [`canonical_json`](../services/storage/src/storage_service/use_cases/store_evidence.py#L51) e [`StoreEvidence`](../services/storage/src/storage_service/use_cases/store_evidence.py#L75) (#27), reconferência obrigatória antes de qualquer leitura em [`EvidenceQueries._verified`](../services/storage/src/storage_service/use_cases/query.py#L301) (#28) e relatório PDF com hashes e CPF mascarado em [`render_report`](../services/storage/src/storage_service/adapters/report.py#L100) (#117).
  - *Geração de Logs Estruturados e Cadeia Imutável*: emissão sistemática de [`AuditEvent`](../libs/python/common/src/veriditi_common/audit.py#L128) (com `tenant_id`) e sanitização automática em [`redact_sensitive`](../libs/python/common/src/veriditi_common/logging.py#L202), encadeamento criptográfico em [`canonical_event`](../services/monitoring/src/monitoring_service/chain.py#L42) e [`chain_hash`](../services/monitoring/src/monitoring_service/chain.py#L78), validação em [`VerifyChain`](../services/monitoring/src/monitoring_service/use_cases/verify_chain.py#L33) e publicação diária de âncora em [`publish_anchor`](../services/monitoring/src/monitoring_service/anchor.py#L33) (#34, #110).

### 1.4 Decisões Arquiteturais Contempladas
- **Aplicação Web** (`apps/web` com Next.js 16 BFF consumindo o `API Gateway`, [ADR-006](adr/0006-aplicacao-web.md), [ADR-017](adr/0017-aplicacao-web-nextjs-com-bff.md)).
- **Verificação do Email do Usuario** (`POST /auth/verify-email` e `POST /auth/verify-email/resend`, [#8](https://github.com/Jaedsonn/Veridit/issues/8), [ADR-007](adr/0007-verificacao-do-email-do-usuario.md)).
- **Recuperação da Conta Por Link Via Email** (`POST /auth/password/forgot` e `/reset`, [#19](https://github.com/Jaedsonn/Veridit/issues/19), [ADR-008](adr/0008-recuperacao-da-conta-por-link-via-email.md)).
- **Verificação em Multiplas Etapas** (TOTP, código por e-mail e códigos de recuperação; `MfaRequiredResult` / `MfaSetupRequiredResult` no login, [#18](https://github.com/Jaedsonn/Veridit/issues/18) e [#20](https://github.com/Jaedsonn/Veridit/issues/20), [ADR-009](adr/0009-verificacao-em-multiplas-etapas.md)).
- **Divisão dos Bancos de Dados e Multi-tenancy** (posse por serviço e privilégios restritos pelas ADRs [010](adr/0010-divisao-dos-bancos-de-dados.md), [014](adr/0014-mysql-como-banco-de-dados-central.md), [015](adr/0015-log-storage-em-database-mysql-separada.md) e [020](adr/0020-banco-central-compartilhado-com-posse-por-servico.md); suporte a organizações, papéis `admin`/`member` e compartilhamento de carteira e provas pela [ADR-026](adr/0026-bancos-de-dados-com-organizacoes.md); particionamento `HASH(tenant_id)` x 8 pela [ADR-027](adr/0027-adicao-organizacoes-banco-de-dados.md) com limitação conhecida de banco compartilhado para órgãos públicos; e exclusão do requisito *on-premises* pela [ADR-028](adr/0028-justificativa-ausencia-do-novo-requisito-4.md)).
- **Confirmação da Integridade das Provas Por Hash e Captura Interativa** (serviço `storage` com MinIO Object Lock, SHA-256 em *streaming*, manifest canônico e relatório PDF, [#27](https://github.com/Jaedsonn/Veridit/issues/27); `HashHex` em `CHAR(64) ascii_bin`; captura automatizada e captura interativa de aba compartilhada pela [ADR-032](adr/0032-captura-interativa.md)).
- **Geração de Logs Estruturados, Outbox e Redis Streams** (`veriditi_common.logging`, `veriditi_common.audit`, [#4](https://github.com/Jaedsonn/Veridit/issues/4); evolução da [ADR-016](adr/0016-comunicacao-interna-http-fire-and-forget.md) para outbox transacional por produtor + Redis Streams + DLQ na [ADR-031](adr/0031-outbox-e-redis-streams.md), mantendo a pendência **#35** de limpeza de logs operacionais).
- **Pagamento Por Serviço Externo e Dois Caminhos de Pagamento** (isolamento no `Serviço de Pagamento` com `SandboxPixProvider` da [ADR-025](adr/0025-provedor-pix-sandbox-e-faturamento.md) e PIX/Checkout Pro do Mercado Pago com webhook assinado pela [ADR-029](adr/0029-dois-caminhos-de-pagamento-req06.md), #23 e #115).
- **Verificação Manual da Inscrição na OAB** (conferência no CNA por operador via CLI `auth_service.cli` com trilha auditável e histórico em `oab_situation_periods`, #64, [ADR-030](adr/0030-verificacao-da-oab.md)).

---

## 2. Visão Geral da Estrutura Interna (`Ports & Adapters`)

Dentro da **Arquitetura Baseada em Serviços (SBA)**, os serviços Python (`auth`, `gateway`, `payment`, `notification`, `capture`, `storage`, `monitoring`) organizam seu código segundo a Arquitetura Limpa / Hexagonal (*Ports & Adapters*), separando responsabilidades em quatro camadas. No `services/auth`, essa estrutura apresenta-se assim:

```mermaid
flowchart TD
    API["Camada HTTP e CLI<br/>api/auth.py, api/mfa.py, api/profile.py,<br/>api/organizations.py, cli.py, schemas.py"]
    UC["Camada de Aplicação (Casos de Uso)<br/>use_cases/register_user.py, verify_email.py,<br/>authenticate_user.py, mfa.py, password_reset.py,<br/>profile.py, oab_registrations.py, organizations.py"]
    PORTS["Camada de Portas (Abstrações / Protocols)<br/>ports.py + veriditi_common (AuditLogger, Notifier)"]
    DOM["Camada de Domínio Puro<br/>domain/entities.py, errors.py, password_policy.py,<br/>verification_code.py, recovery_code.py, reset_token.py,<br/>cpf.py, oab.py, cnpj.py, organization.py"]
    ADAPT["Camada de Adaptadores (Infraestrutura)<br/>adapters/repositories.py, password_hasher.py,<br/>token_issuer.py, clock.py, cpf_protector.py,<br/>secret_cipher.py, totp.py + veriditi_common/outbox.py"]

    API --> UC
    UC --> PORTS
    UC --> DOM
    ADAPT -. implementa .-> PORTS
```

### 2.1 Diagrama de classes do auth

As setas tracejadas com ponta vazada indicam "implementa"; as tracejadas simples indicam "depende de". Todos os casos de uso que auditam ou consultam o tempo também recebem `Clock` e `AuditLogger` (omitidos das setas por legibilidade), e `AuditLogger` e `Notifier` vêm de `veriditi_common`, tendo agora implementações tanto de Outbox transacional ([`OutboxAuditLogger`](../libs/python/common/src/veriditi_common/outbox.py#L80) e [`OutboxNotifier`](../libs/python/common/src/veriditi_common/outbox.py#L104), [ADR-031](adr/0031-outbox-e-redis-streams.md)) quanto HTTP ([`HttpAuditLogger`](../libs/python/common/src/veriditi_common/audit.py#L201) e [`HttpNotifier`](../libs/python/common/src/veriditi_common/notifications.py#L52)) e em memória para testes.

Os casos de uso de organizações e contexto da [ADR-026](adr/0026-bancos-de-dados-com-organizacoes.md) (#103–#105) estão implementados sobre a porta `OrganizationRepository`: `RegisterUser` cria o tenant pessoal na mesma transação do cadastro; `AuthenticateUser` delega ao `MfaGate` e ao `SessionIssuer`, que abre a sessão no tenant pessoal; `SwitchContext` (RF24) troca o contexto ativo da sessão (`refresh_tokens.tenant_id`); `RefreshSession` preserva o tenant e relê o papel sob *lock* compartilhado; `CreateOrganization`, `ListMyOrganizations`, `ListMembers`, `AddMember`, `ChangeMemberRole`, `RemoveMember` e `LeaveOrganization` gerem organizações e vínculos (com `_AuditedUseCase`, `_MembershipMutation` e `_Removal` compartilhando auditoria e transações). Ficam omitidos do diagrama, por legibilidade, `ResendVerificationCode`, `LogoutUser`, `RequestPasswordReset`, `ResetPassword`, os casos de uso de setup do MFA (`StartTotpSetup`, `ConfirmTotpSetup`, `SendMfaEmailCode`, `VerifyMfa`) e os de OAB (`AddOabRegistration`, `ListOabRegistrations`, `ReviewOabRegistration`, `TransferOabRegistration`), bem como as portas `PasswordResetTokenRepository`, `MfaRepository`, `MfaChallengeRepository`, `SecretCipher`, `TotpGenerator` e `OabRegistrationRepository`, que seguem exatamente o mesmo padrão hexagonal.

```mermaid
classDiagram
    direction LR

    class RegisterUser
    class VerifyEmail
    class AuthenticateUser
    class SessionIssuer
    class RefreshSession
    class SwitchContext
    class GetProfile
    class UpdateProfile
    class ChangePassword
    class CreateOrganization
    class ListMyOrganizations
    class ListMembers
    class AddMember
    class ChangeMemberRole
    class RemoveMember
    class LeaveOrganization

    class PasswordHasher {
        <<Protocol>>
    }
    class TokenIssuer {
        <<Protocol>>
        +issue_access_token(user_id, email, now, tenant, session_id)
        +generate_refresh_token()
        +hash_refresh_token(raw_token)
        +issue_mfa_token(user_id, challenge_id, now)
        +decode_mfa_token(token, now)
    }
    class CpfProtector {
        <<Protocol>>
    }
    class UserRepository {
        <<Protocol>>
    }
    class VerificationCodeRepository {
        <<Protocol>>
    }
    class RefreshTokenRepository {
        <<Protocol>>
    }
    class OabRegistrationRepository {
        <<Protocol>>
    }
    class MfaRepository {
        <<Protocol>>
    }
    class OrganizationRepository {
        <<Protocol>>
        +create_personal_tenant(user_id, now, commit)
        +ensure_personal_tenant(user_id, now)
        +personal_tenant_of(user_id)
        +create_organization(cnpj, legal_name, trade_name, created_by_user_id, now)
        +list_for_user(user_id)
        +lock_organization(organization_id)
        +lock_membership_shared(organization_id, user_id)
        +members_with_users(organization_id)
        +add_member(organization_id, user_id, role, added_by_user_id, now, commit)
        +update_role(organization_id, user_id, role, now)
        +remove_member(organization_id, user_id)
        +commit()
        +rollback()
    }
    class Clock {
        <<Protocol>>
    }
    class Notifier {
        <<Protocol>>
    }
    class AuditLogger {
        <<Protocol>>
    }

    class Argon2PasswordHasher
    class PyJwtTokenIssuer
    class AesGcmCpfProtector
    class SqlAlchemyUserRepository
    class SqlAlchemyVerificationCodeRepository
    class SqlAlchemyRefreshTokenRepository
    class SqlAlchemyOabRegistrationRepository
    class SqlAlchemyOrganizationRepository
    class SystemClock
    class FakeClock
    class OutboxNotifier
    class HttpNotifier
    class OutboxAuditLogger
    class HttpAuditLogger

    RegisterUser ..> UserRepository
    RegisterUser ..> VerificationCodeRepository
    RegisterUser ..> PasswordHasher
    RegisterUser ..> CpfProtector
    RegisterUser ..> OabRegistrationRepository
    RegisterUser ..> OrganizationRepository
    RegisterUser ..> Notifier
    VerifyEmail ..> UserRepository
    VerifyEmail ..> VerificationCodeRepository
    VerifyEmail ..> Notifier
    AuthenticateUser ..> UserRepository
    AuthenticateUser ..> PasswordHasher
    AuthenticateUser ..> SessionIssuer
    SessionIssuer ..> RefreshTokenRepository
    SessionIssuer ..> TokenIssuer
    SessionIssuer ..> OrganizationRepository
    RefreshSession ..> UserRepository
    RefreshSession ..> RefreshTokenRepository
    RefreshSession ..> OrganizationRepository
    RefreshSession ..> TokenIssuer
    SwitchContext ..> UserRepository
    SwitchContext ..> RefreshTokenRepository
    SwitchContext ..> OrganizationRepository
    SwitchContext ..> TokenIssuer
    GetProfile ..> UserRepository
    GetProfile ..> CpfProtector
    GetProfile ..> MfaRepository
    GetProfile ..> OabRegistrationRepository
    GetProfile ..> OrganizationRepository
    UpdateProfile ..> UserRepository
    UpdateProfile ..> CpfProtector
    UpdateProfile ..> MfaRepository
    UpdateProfile ..> OabRegistrationRepository
    UpdateProfile ..> OrganizationRepository
    ChangePassword ..> UserRepository
    ChangePassword ..> RefreshTokenRepository
    ChangePassword ..> PasswordHasher
    ChangePassword ..> TokenIssuer
    CreateOrganization ..> OrganizationRepository
    ListMyOrganizations ..> OrganizationRepository
    ListMembers ..> OrganizationRepository
    AddMember ..> OrganizationRepository
    AddMember ..> UserRepository
    ChangeMemberRole ..> OrganizationRepository
    RemoveMember ..> OrganizationRepository
    RemoveMember ..> RefreshTokenRepository
    LeaveOrganization ..> OrganizationRepository
    LeaveOrganization ..> RefreshTokenRepository

    Argon2PasswordHasher ..|> PasswordHasher
    PyJwtTokenIssuer ..|> TokenIssuer
    AesGcmCpfProtector ..|> CpfProtector
    SqlAlchemyUserRepository ..|> UserRepository
    SqlAlchemyVerificationCodeRepository ..|> VerificationCodeRepository
    SqlAlchemyRefreshTokenRepository ..|> RefreshTokenRepository
    SqlAlchemyOabRegistrationRepository ..|> OabRegistrationRepository
    SqlAlchemyOrganizationRepository ..|> OrganizationRepository
    SystemClock ..|> Clock
    FakeClock ..|> Clock
    OutboxNotifier ..|> Notifier
    HttpNotifier ..|> Notifier
    OutboxAuditLogger ..|> AuditLogger
    HttpAuditLogger ..|> AuditLogger
```

---

## 3. Onde e Por Quê cada Princípio SOLID foi Aplicado

### 3.1 SRP — *Single Responsibility Principle* (Princípio da Responsabilidade Única)

> *"Um módulo ou classe deve ter um, e apenas um, motivo para mudar."*

| Onde foi aplicado | Responsabilidade única | Por que foi utilizado (motivação de negócio e arquitetura) |
| :--- | :--- | :--- |
| [`PasswordPolicy`](../services/auth/src/auth_service/domain/password_policy.py#L65) | Validar exclusivamente as regras de complexidade de senha (10 a 128 caracteres, ao menos 1 letra e 1 número). | Isola mudanças na política de senha (RF01 / RNF01) do algoritmo de hash e da persistência. Se a regra de complexidade mudar, nem o caso de uso nem o repositório precisam ser alterados. **Sem isso:** a regra de complexidade ficaria espalhada entre o caso de uso e o hash, e mudar o mínimo de caracteres exigiria editar cadastro, troca de senha e recuperação ao mesmo tempo. |
| [`Argon2PasswordHasher`](../services/auth/src/auth_service/adapters/password_hasher.py#L10) | Calcular e verificar hashes criptográficos Argon2id, incluindo verificação *dummy* em tempo constante. | Separa os parâmetros criptográficos (`time_cost`, `memory_cost`, `parallelism`) da lógica de login e cadastro, permitindo calibrar segurança/performance em um único ponto. **Sem isso:** calibrar o custo do Argon2 exigiria editar a lógica de login, e um erro ali quebraria o fluxo de autenticação inteiro. |
| [`VerificationCodeService`](../services/auth/src/auth_service/domain/verification_code.py#L9) | Gerar códigos CSPRNG de 6 dígitos (`secrets.randbelow`), calcular `HMAC-SHA256` com `VERIFICATION_PEPPER` e comparar hashes em tempo constante (`hmac.compare_digest`). | Centraliza a criptografia de códigos de verificação (RF02 / MFA por e-mail), garantindo que o código em texto puro nunca vaze para a camada de persistência. **Sem isso:** cada caso de uso reimplementaria a geração e a comparação do código, e um `==` no lugar de `compare_digest` abriria um canal de tempo. |
| [`PyJwtTokenIssuer`](../services/auth/src/auth_service/adapters/token_issuer.py#L15) | Emitir Access Tokens JWT assinados com `RS256` (`sub`, `email`, `iat`, `exp`, `iss`, `aud`, `jti`, `sid`, `tid`, `trole`), emitir/decodificar `mfa_token` (`aud="mfa"`) e gerar/hashear Refresh Tokens opacos de 32 bytes com `SHA-256`. | Isola a biblioteca `PyJWT` e a gestão de chaves assimétricas RSA da lógica de rotação de sessão, troca de contexto e detecção de reuso. **Sem isso:** a rotação de sessão e a troca de tenant importariam PyJWT e as chaves RSA, e trocar de algoritmo ou de biblioteca tocaria a regra de reuso de refresh token. |
| [`RegisterUser`](../services/auth/src/auth_service/use_cases/register_user.py#L52), [`VerifyEmail`](../services/auth/src/auth_service/use_cases/verify_email.py#L40), [`AuthenticateUser`](../services/auth/src/auth_service/use_cases/authenticate_user.py#L101), [`ChangePassword`](../services/auth/src/auth_service/use_cases/profile.py#L233) | Cada classe representa um único caso de uso de negócio. | Evita uma classe monolítica `AuthService` ("God Object") que misturaria cadastro, OTP, JWT, rotação de refresh token e edição de perfil. **Sem isso:** um único `AuthService` acumularia dezenas de dependências, e mexer no perfil reabriria cadastro e login nos mesmos testes. |
| [`RecoveryCodeService`](../services/auth/src/auth_service/domain/recovery_code.py#L13) | Gerar os 10 códigos de recuperação (`XXXX-XXXX`, sem caracteres ambíguos), normalizar o que o usuário digita e calcular o HMAC-SHA256 guardado no banco. | O formato e o hash dos códigos ficam num ponto só, usados tanto pela ativação do TOTP quanto pelo fator de recuperação no login (#18). **Sem isso:** a ativação e a verificação normalizariam o código de jeitos diferentes, e um código digitado em minúsculas ou sem hífen não bateria com o hash. |
| [`ChallengeGuard`](../services/auth/src/auth_service/use_cases/mfa.py#L185) | Validar o `mfa_token` contra o estado do desafio em `mfa_challenges`, contar as falhas e consumir o desafio. | As regras do token de MFA (expiração, uso único, trava na 5ª falha) valem igual para setup, código por e-mail e verificação. **Sem isso:** cada um dos quatro casos de uso do MFA repetiria a checagem, e bastaria um esquecer a trava para o código de 6 dígitos ficar aberto a força bruta. |
| [`Cnpj`](../services/auth/src/auth_service/domain/cnpj.py#L41) e [`parse_cnpj`](../services/auth/src/auth_service/domain/cnpj.py#L51) | Normalizar e validar formato e dígitos verificadores de CNPJs numéricos e alfanuméricos (IN RFB 2.229/2024). | Isola a regra de validação do CNPJ dos casos de uso de organização e dos schemas HTTP (#104). **Sem isso:** a regra dos pesos e conversão ASCII ficaria duplicada entre API, domínio e migração de formato. |
| [`_AuditedUseCase`](../services/auth/src/auth_service/use_cases/organizations.py#L125) | Centralizar a regra de atribuição de `tenant_id` nos eventos de auditoria organizacional (gravando na trilha da organização alvo ou herdando o tenant do ator quando `in_tenant=False`). | Evita que `CreateOrganization`, `AddMember`, `ChangeMemberRole`, `RemoveMember` e `LeaveOrganization` dupliquem a construção do `AuditEvent` e a proteção contra gravação em trilha alheia sem vínculo (#104, #110). **Sem isso:** cada mutação de organização montaria os metadados manualmente e uma falha sem vínculo poderia vazar eventos para a trilha de outro tenant. |
| [`OutboxRelay`](../libs/python/common/src/veriditi_common/outbox.py#L148) e [`StreamConsumer`](../libs/python/common/src/veriditi_common/streams.py#L42) | Publicar linhas pendentes no Redis Streams (`FOR UPDATE SKIP LOCKED`, alarme de 5 min, limpeza após 7 dias) e consumir grupos com `XREADGROUP`, `XACK`, `XAUTOCLAIM` e DLQ. | Separa a mecânica de entrega confiável da lógica de domínio dos produtores (`auth`, `payment`, `capture`, `storage`, `notification`) e consumidores (`monitoring`, `notification`) (#37, ADR-031). **Sem isso:** cada serviço reimplementaria polling, locks e reprocessamento em DLQ misturados aos casos de uso. |
| [`canonical_json`](../services/storage/src/storage_service/use_cases/store_evidence.py#L51) | Serializar o manifest da prova de forma canônica (`sort_keys`, separadores compactos). | O hash da prova depende só desta função: qualquer pessoa recalcula o mesmo SHA-256 a partir do `manifest.json` (#27). **Sem isso:** a ordem das chaves ou um espaço a mais mudaria o hash, e a mesma prova teria hashes diferentes conforme quem a serializasse. |
| [`render_report`](../services/storage/src/storage_service/adapters/report.py#L100) | Compor o PDF do registro da prova (ReportLab, miniatura segura com Pillow e escape XML) em *threadpool*. | Isola detalhes de diagramação e biblioteca PDF do fluxo de verificação de hashes e empacotamento `.zip` em [`EvidenceQueries`](../services/storage/src/storage_service/use_cases/query.py#L122) (#117). **Sem isso:** mudanças visuais no PDF ou troca do ReportLab exigiriam editar o caso de uso de consulta e download de provas. |
| [`_prepare_media`](../services/capture/src/capture_service/api/interactive.py#L61) | Validar *magic bytes* (PNG/WebM), limites de tamanho e calcular o SHA-256 da mídia interativa em uma passagem para disco temporário. | Mantém a validação binária separada da orquestração de idempotência, débito e envio ao storage em [`save_interactive_capture`](../services/capture/src/capture_service/api/interactive.py#L88) ([ADR-032](adr/0032-captura-interativa.md)). **Sem isso:** a rota HTTP misturaria leitura de chunks e cabeçalhos binários com a lógica de recuperação de débito. |
| [`canonical_event`](../services/monitoring/src/monitoring_service/chain.py#L42) e [`VerifyChain`](../services/monitoring/src/monitoring_service/use_cases/verify_chain.py#L33) | Serializar eventos de auditoria de forma estável (omitindo `tenant_id` nulo para preservar eventos legados) e verificar a integridade da cadeia (`prev_hash`, `hash`, `head`). | Isola a criptografia da trilha (#34, #110) da ingestão HTTP/Stream (`IngestAuditEvent`) e das consultas de atividade. **Sem isso:** a lógica de verificação ficaria acoplada à tabela de saída ou quebraria os hashes históricos após a coluna `tenant_id`. |
| [`redact_sensitive`](../libs/python/common/src/veriditi_common/logging.py#L202) / [`AuditEvent`](../libs/python/common/src/veriditi_common/audit.py#L128) | Sanitizar recursivamente logs e metadados removendo chaves sensíveis (`password`, `token`, `code`, `secret`, `cpf`). | Garante em um único ponto que nenhum serviço exponha segredos ou CPF nos logs ou eventos de auditoria enviados ao `Serviço de Monitoramento`. **Sem isso:** cada serviço escreveria a própria limpeza de logs, e bastaria um esquecer uma chave para vazar senha, token ou CPF. |

---

### 3.2 OCP — *Open/Closed Principle* (Princípio Aberto/Fechado)

> *"Entidades de software devem estar abertas para extensão, mas fechadas para modificação."*

| Onde foi aplicado | Ponto de extensão | Por que foi utilizado |
| :--- | :--- | :--- |
| [`LoginResult`](../services/auth/src/auth_service/domain/entities.py#L193) (`AuthenticatedResult \| MfaRequiredResult \| MfaSetupRequiredResult`) | Tipo união discriminado retornado por `AuthenticateUser.execute()`. | Na Sprint 1 (#9), o login concluía emitindo `AuthenticatedResult`. Com o MFA (#18), o mesmo `AuthenticateUser.execute()` passou a devolver `MfaRequiredResult` ou `MfaSetupRequiredResult`, decididos pelo `MfaGate`, sem mudar a assinatura do caso de uso. **Sem isso:** trocar o retorno do login para o fluxo de MFA mudaria a assinatura de `AuthenticateUser` e obrigaria a reeditar todos os consumidores. |
| [`VerificationPurpose`](../services/auth/src/auth_service/models.py#L133) (`EMAIL_VERIFICATION`, `MFA`) | Coluna `purpose` parametrizada nos métodos de `VerificationCodeRepository`. | Permite reutilizar a mesma estrutura e repositório de códigos de 6 dígitos tanto para confirmação de e-mail (#8) quanto para o segundo fator por e-mail (#18), sem alterar as queries existentes. **Sem isso:** o segundo fator pediria outra tabela e outro repositório, duplicando as queries de código. |
| [`SecondFactor`](../services/auth/src/auth_service/use_cases/mfa.py#L259) (`TotpFactor`, `EmailCodeFactor`, `RecoveryCodeFactor`) | Um segundo fator novo é uma classe nova com `method` e `verify`, registrada na lista montada em [`get_verify_mfa_use_case`](../services/auth/src/auth_service/dependencies.py#L391). | O [`VerifyMfa`](../services/auth/src/auth_service/use_cases/mfa.py#L538) escolhe o fator pelo `method` da requisição e não conhece TOTP, e-mail nem recuperação: a trava, o consumo do desafio, a auditoria e a emissão da sessão ficam iguais para todos (#18). **Sem isso:** o `VerifyMfa` teria um `if method == ...` por fator, e acrescentar um fator (ex.: chave de segurança) reabriria o código que emite a sessão. |
| [`ObjectStore`](../services/storage/src/storage_service/ports.py#L46) | O Object Storage é uma porta com `start_upload`, `put` e `read`; outro provedor S3 é outro adaptador. | O [`StoreEvidence`](../services/storage/src/storage_service/use_cases/store_evidence.py#L75) só calcula hashes e decide quando concluir os envios; o MinIO fica em [`S3ObjectStore`](../services/storage/src/storage_service/adapters/s3_store.py#L76) (#27). **Sem isso:** a regra "nenhum arquivo é concluído antes de todos os hashes conferirem" ficaria misturada com chamadas do aiobotocore, e trocar de provedor reescreveria o caso de uso. |
| [`TemplateRegistry`](../services/notification/src/notification_service/registry.py#L18) (`TemplateSpec`, montado em [`build_registry()`](../services/notification/src/notification_service/catalog.py#L150)) | Um e-mail novo é um `TemplateSpec` a mais no catálogo, com a pasta `templates/<nome>/` e o schema do `data`. | Na Sprint 2 (#33), os 8 novos templates (`password_reset`, `password_changed`, `credits_low`, `mfa_code`, `payment_receipt`, `capture_receipt`, `capture_failed`, `audit_anchor`) entraram no catálogo sem alterar uma linha de [`SendNotification`](../services/notification/src/notification_service/use_cases/send_notification.py#L46). **Sem isso:** haveria um `if template == ...` por e-mail dentro do caso de uso, e cada e-mail novo editaria código que já funciona. |
| [`ROUTES`](../services/gateway/src/gateway_service/routes.py#L33) (cada item é uma [`Route`](../services/gateway/src/gateway_service/domain.py#L33)) | Um endpoint ou serviço novo é uma entrada declarativa a mais na tabela, validada na subida. | Todas as rotas da Sprint 2 (`/api/organizations*`, `/api/auth/context`, `/api/webhooks/payments/mercadopago`, `/api/captures*`, `/api/evidences*`, `/api/verify`, `/api/audit/*`, `/api/credits*`) foram adicionadas na tabela sem alterar [`AdmitRequest`](../services/gateway/src/gateway_service/use_cases/admit_request.py#L65) nem [`ReverseProxy`](../services/gateway/src/gateway_service/adapters/reverse_proxy.py#L236). **Sem isso:** o roteamento seria um `if/elif` dentro do gateway, e cada serviço novo editaria o código que protege a entrada do sistema. |
| [`ROLE_PERMISSIONS`](../libs/python/common/src/veriditi_common/tenancy.py#L33) (`Role` → `frozenset[Permission]`) e [`require_permission`](../libs/python/common/src/veriditi_common/security.py#L134) | Um papel novo é uma entrada a mais na matriz da lib comum. As rotas pedem uma `Permission`, nunca um papel. | A [ADR-026](adr/0026-bancos-de-dados-com-organizacoes.md) exige autorização num lugar só; `auth`, `payment`, `capture`, `storage`, `monitoring` e `apps/web` (`can` em [`permissions.ts`](../apps/web/src/lib/permissions.ts#L28)) checam permissões sem acoplar rotas a nomes de papel. **Sem isso:** cada serviço teria `if role == "admin"`, e acrescentar um papel editaria todas as rotas de todos os serviços. |
| [`CaptureStrategy`](../services/capture/src/capture_service/ports.py#L133) e [`StrategyRegistry`](../services/capture/src/capture_service/ports.py#L154) (montado em [`build_registry`](../services/capture/src/capture_service/strategies/__init__.py#L14)) | Um tipo de captura novo é uma classe nova implementando `CaptureStrategy`, registrada por `CaptureType`. | [`ProcessCapture`](../services/capture/src/capture_service/use_cases/captures.py#L248) apenas consulta o registry para [`ScreenshotStrategy`](../services/capture/src/capture_service/strategies/screenshot.py#L48) (#30) ou [`VideoStrategy`](../services/capture/src/capture_service/strategies/video.py#L86) (#31), mantendo iguais o débito, os *timeouts*, o envio ao storage e o estorno em falha. **Sem isso:** adicionar gravação de vídeo ou uma nova modalidade exigiria `if/elif` dentro do loop do worker. |
| [`PaymentProvider`](../services/payment/src/payment_service/ports.py#L217) e [`_build_provider`](../services/payment/src/payment_service/main.py#L57) | Novos provedores ou meios de pagamento entram por novos adaptadores por trás de `PaymentProvider` (`create_pix_charge`, `create_checkout`, `verify_webhook`, `fetch_payment`). | Na Sprint 2 (#23 e #115, [ADR-029](adr/0029-dois-caminhos-de-pagamento-req06.md)), [`MercadoPagoProvider`](../services/payment/src/payment_service/adapters/mercadopago_provider.py#L64) passou a operar ao lado de [`SandboxPixProvider`](../services/payment/src/payment_service/adapters/sandbox_provider.py#L66) atendendo `PaymentMethod.PIX` e `PaymentMethod.MERCADOPAGO`, sem modificar [`ConfirmPayment`](../services/payment/src/payment_service/use_cases/orders.py#L314) nem [`ProcessPaymentNotice`](../services/payment/src/payment_service/use_cases/webhooks.py#L15). **Sem isso:** integrar o provedor real e o Checkout Pro obrigaria a reescrever confirmação, webhooks e reconciliação. |
| [`AuditLogger`](../libs/python/common/src/veriditi_common/audit.py#L197) e [`Notifier`](../libs/python/common/src/veriditi_common/notifications.py#L48) | Novos transportes entram como novas classes que implementam o `Protocol`, selecionadas por composição. | **Comprovado na entrega da #37 ([ADR-031](adr/0031-outbox-e-redis-streams.md)):** nos produtores que consomem os protocolos diretamente (`auth`, `capture`, `storage`, `notification` e eventos não financeiros do `payment`), [`OutboxAuditLogger`](../libs/python/common/src/veriditi_common/outbox.py#L80) e [`OutboxNotifier`](../libs/python/common/src/veriditi_common/outbox.py#L104) foram introduzidos via [`compose_events`](../libs/python/common/src/veriditi_common/outbox.py#L342) (`EVENTS_TRANSPORT=outbox\|http`) substituindo o HTTP *fire-and-forget* sem alterar os casos de uso. **Exceção dos eventos financeiros do `payment`:** `ConfirmPayment`, `DebitCredits` e `RefundCredits` não usam apenas `compose_events`/`OutboxAuditLogger` (que abre transação própria separada), pois precisam gravar na mesma transação do movimento contábil; por isso usam [`MoneyEvents`](../services/payment/src/payment_service/use_cases/money_events.py#L7) (`stage()` antes do `commit` e `flush()` depois) escrevendo em `UnitOfWork.outbox` (`TxOutbox`). **Sem isso:** fora dos eventos financeiros, migrar de HTTP direto para outbox + Redis Streams obrigaria editar todos os casos de uso produtores; no `payment`, usar apenas `OutboxAuditLogger` quebraria a atomicidade entre movimento e evento. |

---

### 3.3 LSP — *Liskov Substitution Principle* (Princípio da Substituição de Liskov)

> *"Subtipos devem ser substituíveis por seus tipos base sem alterar a corretude do programa."*

| Abstração (`Protocol`) | Implementação de Produção | Implementação Alternativa / Teste | Garantia de Substituibilidade (LSP) |
| :--- | :--- | :--- | :--- |
| [`AuditLogger`](../libs/python/common/src/veriditi_common/audit.py#L197) | [`OutboxAuditLogger`](../libs/python/common/src/veriditi_common/outbox.py#L80) (grava em `<serviço>_outbox` e degrada para HTTP se o banco falhar) e [`HttpAuditLogger`](../libs/python/common/src/veriditi_common/audit.py#L201) (envia `POST /internal/events` com fallback para log estruturado) | [`InMemoryAuditLogger`](../libs/python/common/src/veriditi_common/audit.py#L257) (acumula eventos em memória nos testes) | Todas aceitam o mesmo `AuditEvent` e expõem `record`. Os adaptadores de produção absorvem falhas de infraestrutura (fallback banco → HTTP → log estruturado), mantendo o fluxo do usuário íntegro. O `InMemoryAuditLogger` revalida o evento e **propaga** erro em payload inválido, garantindo nos testes a mesma validação que o monitoring aplica. **Sem isso:** o fake aceitaria eventos inválidos que o consumidor rejeitaria em produção, ou a troca de HTTP para Outbox exigiria tratamento diferente nos chamadores. |
| [`Notifier`](../libs/python/common/src/veriditi_common/notifications.py#L48) | [`OutboxNotifier`](../libs/python/common/src/veriditi_common/outbox.py#L104) (grava na tabela outbox com fallback para HTTP) e [`HttpNotifier`](../libs/python/common/src/veriditi_common/notifications.py#L52) | [`InMemoryNotifier`](../libs/python/common/src/veriditi_common/notifications.py#L96) (captura `NotificationRequest` em memória nos testes) | Todas aceitam `NotificationRequest` com `idempotency_key` e completam de forma resiliente, permitindo testar verificação de e-mail, MFA, recibos de pagamento e captura sem servidor SMTP nem Redis. **Sem isso:** os testes precisariam de um serviço de notificação no ar ou passariam com contratos divergentes. |
| [`Clock`](../services/auth/src/auth_service/ports.py#L37) | [`SystemClock`](../services/auth/src/auth_service/adapters/clock.py#L6) | [`FakeClock`](../services/auth/src/auth_service/adapters/clock.py#L13) | Ambas retornam `datetime` *timezone-aware* em UTC. Substituir `SystemClock` por `FakeClock` permite avançar o tempo (`clock.advance(...)`) e testar determinísticamente expiração de códigos (15 min), *cooldown* (60 s), janela de 1 h e expiração de desafios/tokens. **Sem isso:** os testes dariam `sleep` reais ou quebrariam comparações por `datetime` *naive* só em ambiente de teste. |
| [`EmailSender`](../services/notification/src/notification_service/ports.py#L21) | [`SmtpEmailSender`](../services/notification/src/notification_service/adapters/smtp_sender.py#L110) (uma conexão SMTP por envio) | [`InMemoryEmailSender`](../services/notification/src/notification_service/adapters/memory_sender.py#L4) e [`FailingEmailSender`](../services/notification/src/notification_service/adapters/memory_sender.py#L14) | Todas aceitam `OutgoingEmail` e sinalizam falhas exclusivamente via `EmailDeliveryError`, cujo atributo `permanent` decide se há nova tentativa. **Sem isso:** a política de 3 tentativas só seria testável contra SMTP real, ou um fake com exceção genérica não acionaria o *retry*. |
| [`Scheduler`](../services/notification/src/notification_service/ports.py#L47) | [`DeferredScheduler`](../services/notification/src/notification_service/dependencies.py#L18) (na rota HTTP, adia para depois da resposta) e [`InlineScheduler`](../services/notification/src/notification_service/consumer.py#L17) (no consumidor Redis Streams, coleta para aguardar antes do `XACK`) | Os mesmos dois em testes de API e de consumidor | Ambos expõem `schedule(task)` e preservam o contrato do [`SendNotification`](../services/notification/src/notification_service/use_cases/send_notification.py#L46): no HTTP a resposta `202` não espera o SMTP, enquanto no consumidor o `XACK` só ocorre após a tentativa de envio. **Sem isso:** o consumidor de Redis confirmaria a mensagem antes da tentativa SMTP, podendo perder e-mails em caso de queda. |
| [`SecondFactor`](../services/auth/src/auth_service/use_cases/mfa.py#L259) | [`TotpFactor`](../services/auth/src/auth_service/use_cases/mfa.py#L267), [`EmailCodeFactor`](../services/auth/src/auth_service/use_cases/mfa.py#L287) e [`RecoveryCodeFactor`](../services/auth/src/auth_service/use_cases/mfa.py#L303) | Os mesmos três, com `InMemoryNotifier` e `FakeClock` | Todos recebem usuário, código e instante, e só retornam `True` após consumir atomicamente o código (passo TOTP, código de e-mail ou código de recuperação). O `VerifyMfa` trata os três de modo uniforme, inclusive na contagem de falhas para trava do desafio. **Sem isso:** um fator que retornasse `True` sem consumir permitiria reutilizar o mesmo código para abrir múltiplas sessões. |
| [`PaymentProvider`](../services/payment/src/payment_service/ports.py#L217) | [`MercadoPagoProvider`](../services/payment/src/payment_service/adapters/mercadopago_provider.py#L64) (PIX e Checkout Pro reais com webhook HMAC, #23/#115) e [`SandboxPixProvider`](../services/payment/src/payment_service/adapters/sandbox_provider.py#L66) (BR Code local e página simulada, ADR-025) | Fakes/stubs injetáveis via `create_app(..., provider=...)` | Ambos implementam `create_pix_charge`, `create_checkout`, `verify_webhook` (o sandbox retorna `None` por não receber webhooks externos) e `fetch_payment`, levantando apenas `ProviderError` em falhas de comunicação. **Sem isso:** alternar entre `sandbox` e `mercadopago` alteraria o tratamento de erro ou o fluxo de criação/confirmação de pedidos. |
| [`ObjectStore`](../services/storage/src/storage_service/ports.py#L46) | [`S3ObjectStore`](../services/storage/src/storage_service/adapters/s3_store.py#L76) (MinIO com Object Lock) | [`InMemoryObjectStore`](../services/storage/src/storage_service/adapters/memory_store.py#L47) | Ambos só tornam o objeto visível no `complete`, criam versão imutável devolvendo `version_id` e `retain_until`, e descartam partes no `abort`. O adaptador S3 é validado contra MinIO real (`make storage-test-s3`). **Sem isso:** testes de hash divergente passariam num fake que gravasse antes do `complete`, mas em produção o objeto ficaria travado pelo Object Lock. |
| [`Timeline`](../services/storage/src/storage_service/ports.py#L91) | [`MonitoringTimeline`](../services/storage/src/storage_service/adapters/monitoring_timeline.py#L18) (consulta `GET /internal/events` com degradação para lista vazia) | [`InMemoryTimeline`](../services/storage/src/storage_service/adapters/memory_timeline.py#L6) | Ambos implementam `events_for(resource_type, resource_id)` retornando `list[TimelineEntry]`, permitindo montar `linha-do-tempo.json` e `GET /evidences/{id}/audit` sem acoplar a geração de pacotes `.zip` à disponibilidade do monitoring. **Sem isso:** o download do pacote `.zip` da prova falharia quando o serviço de monitoramento estivesse indisponível. |
| [`AuditEventRepository`](../services/monitoring/src/monitoring_service/ports.py#L16) | [`SqlAlchemyAuditEventRepository`](../services/monitoring/src/monitoring_service/adapters/sqlalchemy_repo.py#L75) | [`InMemoryAuditEventRepository`](../services/monitoring/src/monitoring_service/adapters/memory_repo.py#L10) | Ambos aplicam deduplicação idempotente por `event_id` (retornando `False` sem sobrescrever) e calculam o encadeamento exato com `canonical_event` e `chain_hash`, permitindo rodar `IngestAuditEvent` e `VerifyChain` com comportamento equivalente em memória e no MySQL. **Sem isso:** um fake que ignorasse o hash ou duplicasse `event_id` invalidaria os testes de integridade e idempotência da trilha. |

---

### 3.4 ISP — *Interface Segregation Principle* (Princípio da Segregação de Interfaces)

> *"Nenhum cliente deve ser forçado a depender de métodos que não utiliza."*

Em vez de repositórios genéricos monolíticos ou interfaces inchadas, cada serviço segrega suas portas por coesão funcional:

- **Auth (`services/auth` — [`ports.py`](../services/auth/src/auth_service/ports.py#L109))**:
  - **[`UserRepository`](../services/auth/src/auth_service/ports.py#L109)**: apenas operações sobre `User` (`create`, `get_by_id`, `get_by_email`, `mark_email_verified`, `update_name`, `update_password_hash`, `update_oab`).
  - **[`VerificationCodeRepository`](../services/auth/src/auth_service/ports.py#L167)**: apenas operações sobre códigos de 6 dígitos (`create_and_invalidate_previous`, `get_latest_active`, `get_latest_for_user`, `count_created_since`, `increment_attempts`, `mark_consumed`).
  - **[`RefreshTokenRepository`](../services/auth/src/auth_service/ports.py#L227)**: apenas sessões de refresh (`create`, `get_by_hash`, `rotate_token`, `switch_tenant`, `revoke`, `revoke_in_tenant`, `revoke_all_for_user`, `revoke_for_tenant_member`).
  - **[`PasswordHasher`](../services/auth/src/auth_service/ports.py#L45)** vs. **[`TokenIssuer`](../services/auth/src/auth_service/ports.py#L59)**: casos de uso que não emitem JWT (como `RegisterUser`, `VerifyEmail`, `UpdateProfile`) não dependem de chaves RSA ou PyJWT; e `GetProfile` ([`profile.py`](../services/auth/src/auth_service/use_cases/profile.py#L143)) recebe só portas de leitura (`UserRepository`, `CpfProtector`, `MfaRepository`, `OabRegistrationRepository`, `OrganizationRepository`), sem `PasswordHasher`, `TokenIssuer`, `RefreshTokenRepository` ou `Notifier`.
  - **MFA, Recuperação, CPF, OAB e Organizações**: [`MfaRepository`](../services/auth/src/auth_service/ports.py#L369), [`MfaChallengeRepository`](../services/auth/src/auth_service/ports.py#L395), [`SecretCipher`](../services/auth/src/auth_service/ports.py#L345), [`TotpGenerator`](../services/auth/src/auth_service/ports.py#L355), [`PasswordResetTokenRepository`](../services/auth/src/auth_service/ports.py#L312), [`CpfProtector`](../services/auth/src/auth_service/ports.py#L95), [`OabRegistrationRepository`](../services/auth/src/auth_service/ports.py#L421) e [`OrganizationRepository`](../services/auth/src/auth_service/ports.py#L475) são portas independentes: `EmailCodeFactor` não recebe cifra nem gerador TOTP, `ListMyOrganizations` e `ListMembers` ([`organizations.py`](../services/auth/src/auth_service/use_cases/organizations.py#L210-L220)) dependem **exclusivamente** de `OrganizationRepository`, e `ListOabRegistrations` ([`oab_registrations.py`](../services/auth/src/auth_service/use_cases/oab_registrations.py#L107)) depende **exclusivamente** de `OabRegistrationRepository`.
- **Payment (`services/payment` — [`ports.py`](../services/payment/src/payment_service/ports.py#L33))**: [`PackageRepository`](../services/payment/src/payment_service/ports.py#L33), [`OrderRepository`](../services/payment/src/payment_service/ports.py#L49), [`WalletRepository`](../services/payment/src/payment_service/ports.py#L108), [`WebhookEventRepository`](../services/payment/src/payment_service/ports.py#L169), [`TxOutbox`](../services/payment/src/payment_service/ports.py#L195), [`UnitOfWork`](../services/payment/src/payment_service/ports.py#L202), [`PaymentProvider`](../services/payment/src/payment_service/ports.py#L217) e [`QrRenderer`](../services/payment/src/payment_service/ports.py#L241) são separados: `ListPackages` recebe só `PackageRepository`, `GetBalance` e `GetStatement` só `WalletRepository`, e `ConfirmPayment` não depende de `PaymentProvider` nem de `QrRenderer`.
- **Capture (`services/capture` — [`ports.py`](../services/capture/src/capture_service/ports.py#L29))**: [`CaptureRepository`](../services/capture/src/capture_service/ports.py#L29), [`Credits`](../services/capture/src/capture_service/ports.py#L68), [`CaptureQueue`](../services/capture/src/capture_service/ports.py#L91), [`UrlGuard`](../services/capture/src/capture_service/ports.py#L97), [`CaptureStrategy`](../services/capture/src/capture_service/ports.py#L133) e [`EvidenceStore`](../services/capture/src/capture_service/ports.py#L147) segregam a API (`RequestCapture`, que só enfileira e debita) do worker (`ProcessCapture`, que executa Playwright e envia ao storage sem conhecer `CaptureQueue`).
- **Storage (`services/storage` — [`ports.py`](../services/storage/src/storage_service/ports.py#L18))**: [`Hasher`](../services/storage/src/storage_service/ports.py#L18), [`ObjectStore`](../services/storage/src/storage_service/ports.py#L46), [`EvidenceRepository`](../services/storage/src/storage_service/ports.py#L60), [`Timeline`](../services/storage/src/storage_service/ports.py#L91), [`ReportProfile`](../services/storage/src/storage_service/ports.py#L103) e [`ReportRenderer`](../services/storage/src/storage_service/ports.py#L104) são separados: `StoreEvidence` não depende de `Timeline` nem relatório, `VerifyHash` não toca `ObjectStore`, e `ReportProfile` (`AuthReportProfile`) expõe apenas `(user_id, email) -> ReportAuthor` com nome e CPF mascarado.
- **Notification (`services/notification` — [`ports.py`](../services/notification/src/notification_service/ports.py#L15))**: [`EmailRenderer`](../services/notification/src/notification_service/ports.py#L15) (`render`), [`EmailSender`](../services/notification/src/notification_service/ports.py#L21) (`send`), [`NotificationRepository`](../services/notification/src/notification_service/ports.py#L27) e [`Scheduler`](../services/notification/src/notification_service/ports.py#L47) são separados: testar o renderer não exige SMTP e testar envio não exige banco.

**Sem isso:** casos de uso simples como `RegisterUser`, `ListMyOrganizations`, `VerifyHash` ou `ListPackages` herdariam métodos de sessão, bucket ou gateway de pagamento que nunca chamam, cada fake de teste teria de implementar interfaces gigantes e uma mudança em refresh token ou relatório PDF quebraria testes de domínios não relacionados.

---

### 3.5 DIP — *Dependency Inversion Principle* (Princípio da Inversão de Dependência)

> *"Módulos de alto nível não devem depender de módulos de baixo nível. Ambos devem depender de abstrações."*

1. **Casos de uso desacoplados de frameworks**: nenhum módulo em `services/auth/src/auth_service/use_cases/` ou `domain/` (bem como nos `use_cases/` e `domain.py` de `gateway`, `payment`, `notification`, `capture`, `storage` e `monitoring`) importa `fastapi`, `sqlalchemy`, `argon2`, `jwt`, `aiobotocore`, `playwright` ou `reportlab`. Todos dependem exclusivamente dos `Protocol`s e tipos definidos em seus respectivos `ports.py` (como [`auth_service/ports.py`](../services/auth/src/auth_service/ports.py#L37)) e em `veriditi_common`. **Sem isso:** trocar MySQL, Argon2, MinIO ou Playwright exigiria editar regras de negócio e impossibilitaria testes rápidos sem infraestrutura.
2. **Injeção de Dependências explícita na borda HTTP (`auth`)**: [`dependencies.py`](../services/auth/src/auth_service/dependencies.py#L228) atua como *Composition Root*, ligando adaptadores concretos (`SqlAlchemyUserRepository`, `SqlAlchemyOrganizationRepository`, `Argon2PasswordHasher`, `PyJwtTokenIssuer`) aos casos de uso via `Depends` do FastAPI. Na lib comum, [`get_audit_logger`](../libs/python/common/src/veriditi_common/audit.py#L282) e [`get_notifier`](../libs/python/common/src/veriditi_common/notifications.py#L117) leem o logger de `app.state` (que com `EVENTS_TRANSPORT=outbox` é `OutboxAuditLogger` / `OutboxNotifier`, gravando imediatamente em transação curta sem adiar, e com `http` é envolvido por [`BackgroundAuditLogger`](../libs/python/common/src/veriditi_common/audit.py#L269) / [`BackgroundNotifier`](../libs/python/common/src/veriditi_common/notifications.py#L104)). **Sem isso:** cada caso de uso instanciaria seus próprios adaptadores e transportes, duplicando configuração e fiação em dezenas de pontos.
3. **Facilidade de teste e substituição**: na fixture [`client`](../services/auth/tests/conftest.py#L179), [`create_app`](../services/auth/src/auth_service/main.py#L226) recebe `audit_logger`, `notifier`, `clock`, `password_hasher`, `token_issuer` e `cpf_protector` por parâmetro e os registra em `app.state` sem *monkeypatching* invasivo (padrão replicado nas fábricas `create_app` de `gateway`, `payment`, `capture`, `storage` e `monitoring`). **Sem isso:** os testes dependeriam de `monkeypatch` frágil em módulos internos ou de todos os serviços externos no ar.
4. **Gateway (e transparência sobre o *backlog* `#63`)**: [`build_gateway`](../services/gateway/src/gateway_service/dependencies.py#L24) compõe o gateway recebendo [`JwtVerifier`](../services/gateway/src/gateway_service/ports.py#L9) e [`RateLimiter`](../services/gateway/src/gateway_service/ports.py#L15); [`AdmitRequest`](../services/gateway/src/gateway_service/use_cases/admit_request.py#L65) conhece apenas essas abstrações. Em produção, [`create_app`](../services/gateway/src/gateway_service/main.py#L41) ainda injeta o adaptador local [`InMemoryTokenBucket`](../services/gateway/src/gateway_service/adapters/token_bucket.py#L22), pois o adaptador distribuído em Redis (**#63**) permaneceu nos ~10% pendentes — mas o `Protocol` assíncrono `RateLimiter` deixa a troca isolada na composição, sem tocar a regra de admissão. **Sem isso:** implementar o rate limit distribuído em Redis exigiria reescrever `AdmitRequest` e os testes de JWT precisariam de chaves RSA reais em toda suíte.
5. **Notification**: [`get_send_notification`](../services/notification/src/notification_service/dependencies.py#L43) e [`build_send_notification`](../services/notification/src/notification_service/dependencies.py#L28) montam `SendNotification` a partir das portas de [`ports.py`](../services/notification/src/notification_service/ports.py#L15) (`EmailRenderer`, `EmailSender`, `NotificationRepository`, `Scheduler`), permitindo ao consumidor Redis Streams ([`build_notification_consumer`](../services/notification/src/notification_service/consumer.py#L48)) reutilizar o mesmo caso de uso com `InlineScheduler`. **Sem isso:** o caso de uso criaria conexões SMTP e sessões SQL diretamente, impedindo a reutilização entre HTTP e Redis Streams.
6. **Payment (`REQ05`, `REQ06`, `#23`, `#115`, `#37`)**: [`CreateOrder`](../services/payment/src/payment_service/use_cases/orders.py#L152) e [`ProcessPaymentNotice`](../services/payment/src/payment_service/use_cases/webhooks.py#L15) dependem apenas da porta [`PaymentProvider`](../services/payment/src/payment_service/ports.py#L217), cujo adaptador concreto é selecionado em [`_build_provider`](../services/payment/src/payment_service/main.py#L57) entre [`MercadoPagoProvider`](../services/payment/src/payment_service/adapters/mercadopago_provider.py#L64) e [`SandboxPixProvider`](../services/payment/src/payment_service/adapters/sandbox_provider.py#L66). [`ConfirmPayment`](../services/payment/src/payment_service/use_cases/orders.py#L314), `DebitCredits` e `RefundCredits` dependem de [`UnitOfWork`](../services/payment/src/payment_service/ports.py#L202) (incluindo [`WebhookEventRepository`](../services/payment/src/payment_service/ports.py#L169) e [`TxOutbox`](../services/payment/src/payment_service/ports.py#L195) via [`MoneyEvents`](../services/payment/src/payment_service/use_cases/money_events.py#L7)) para confirmar pedidos, creditar/debitar a carteira do tenant e gravar os eventos financeiros na mesma transação SQL sem importar SQLAlchemy. **Sem isso:** trocar sandbox por Mercado Pago ou acoplar outbox transacional aos créditos exigiria reescrever os casos de uso financeiros.
7. **Capture (`#29`–`#31`, `#109`, `ADR-032`)**: [`get_request_capture`](../services/capture/src/capture_service/dependencies.py#L53) compõe `RequestCapture` com [`CaptureRepository`](../services/capture/src/capture_service/ports.py#L29), [`Credits`](../services/capture/src/capture_service/ports.py#L68) (`HttpCredits`), [`CaptureQueue`](../services/capture/src/capture_service/ports.py#L91) (`ArqCaptureQueue`) e [`UrlGuard`](../services/capture/src/capture_service/ports.py#L97) (`DnsUrlGuard`); no worker, [`process_capture`](../services/capture/src/capture_service/worker.py#L74) compõe `ProcessCapture` com `StrategyRegistry` e [`EvidenceStore`](../services/capture/src/capture_service/ports.py#L147) (`HttpEvidenceStore`). De forma pragmática, na rota síncrona de captura interativa ([`save_interactive_capture`](../services/capture/src/capture_service/api/interactive.py#L144)), `HttpEvidenceStore` é instanciado diretamente com `state.http` em vez de vir de `app.state`, enquanto `state.credits` permanece injetado pela borda. **Sem isso:** `RequestCapture` e `ProcessCapture` importariam `arq`, `httpx` e `playwright`, tornando a saga de débito e estorno intestável sem Redis e navegador reais.
8. **Storage (`#27`, `#28`, `#109`, `#117`)**: [`get_store_evidence`](../services/storage/src/storage_service/dependencies.py#L53) injeta `ObjectStore` (`S3ObjectStore` ou `InMemoryObjectStore`), `EvidenceRepository` e `sha256_hasher` em `StoreEvidence`, mantendo o parsing multipart em streaming na borda HTTP ([`store_from_multipart`](../services/storage/src/storage_service/api/multipart.py#L134)); já [`get_evidence_queries`](../services/storage/src/storage_service/dependencies.py#L85) injeta `Timeline` (`MonitoringTimeline` ou `InMemoryTimeline`), `ReportProfile` (`AuthReportProfile`) e `ReportRenderer` (`render_report`) em `EvidenceQueries`. **Sem isso:** os casos de uso dependeriam de parser multipart, aiobotocore, httpx e ReportLab, e testar verificação de integridade ou `.zip` exigiria MinIO, Auth e Monitoring reais no ar.
9. **Monitoring (`#5`, `#34`, `#37`, `#110`)**: [`dependencies.py`](../services/monitoring/src/monitoring_service/dependencies.py#L25) injeta `AuditEventRepository` em `IngestAuditEvent`, `VerifyChain`, `ListMyActivity` e `ListTenantActivity`; o mesmo `IngestAuditEvent` atende tanto a rota HTTP (`ingest_event` em [`events.py`](../services/monitoring/src/monitoring_service/api/events.py#L42)) quanto o consumidor Redis Streams ([`build_audit_consumer`](../services/monitoring/src/monitoring_service/consumer.py#L33)), e [`publish_anchor`](../services/monitoring/src/monitoring_service/anchor.py#L33) recebe `AuditEventRepository` e `Notifier` por parâmetro. **Sem isso:** ingerir eventos pelo Redis duplicaria a lógica de redação e encadeamento da rota HTTP.
10. **MFA (`#18`)**: os casos de uso de [`mfa.py`](../services/auth/src/auth_service/use_cases/mfa.py#L1) só importam portas: a cifra Fernet fica em [`FernetSecretCipher`](../services/auth/src/auth_service/adapters/secret_cipher.py#L6) e o pyotp em [`PyOtpTotp`](../services/auth/src/auth_service/adapters/totp.py#L9), entregues pelo `create_app`. **Sem isso:** trocar o Fernet por um KMS ou testar a janela de ±1 passo do TOTP exigiria editar a regra de login.

---

## 4. Style Guide Python (PEP 8) e Boas Práticas de Engenharia de Software

- **Conformidade com PEP 8 e Tipagem Estrita**:
  - Verificação automatizada com **Ruff** (`select = ["E", "F", "I", "B", "UP", "ASYNC", "SIM"]`, `line-length = 100` em [`pyproject.toml`](../pyproject.toml#L50-L56)) e **Mypy** para checagem estática de tipos em Python 3.12+ (além de ESLint e `tsc` em `apps/web`).
  - Uso sistemático de `dataclass(frozen=True, slots=True)` para objetos de valor, comandos e resultados imutáveis, com `field(repr=False)` em segredos, tokens e CPFs.
- **Segurança por Design (*Security by Design*)**:
  - Comparações de segredos em tempo constante via `hmac.compare_digest` (token interno `X-Internal-Token` em [`security.py`](../libs/python/common/src/veriditi_common/security.py#L82), códigos de verificação em [`verification_code.py`](../services/auth/src/auth_service/domain/verification_code.py#L43), verificação de integridade do CPF decifrado em [`profile.py`](../services/auth/src/auth_service/use_cases/profile.py#L90) e assinatura HMAC de webhooks do Mercado Pago em [`mercadopago_provider.py`](../services/payment/src/payment_service/adapters/mercadopago_provider.py#L222)).
  - Prevenção de enumeração de contas no login (`verify_dummy` executa Argon2id mesmo quando o e-mail não existe), no reenvio de código (`POST /auth/verify-email/resend` retorna `202 Accepted`), na recuperação de senha (`POST /auth/password/forgot` retorna `202 Accepted`), nas reivindicações de OAB (`POST /auth/register` aceita número já informado como pendente sem revelar outra conta) e no isolamento multi-tenant anti-IDOR (recursos de outro tenant respondem `404`). *(Pendência conhecida: o cadastro em si ainda retorna `409` por campo, #61.)*
  - Prevenção de *Mass Assignment* em `PATCH /me` ([`ProfileUpdate`](../services/auth/src/auth_service/schemas.py#L463) aceita apenas `name` com `extra="ignore"`) e rejeição estrita (`extra="forbid"`) em contratos críticos como `OrganizationCreate`, `MemberCreate`, `SwitchContextRequest`, `AuditEvent` e `NotificationRequest`.
  - Detecção de reuso de Refresh Token (*Refresh Token Rotation*): se um token já rotacionado (`revoke_reason = 'rotated'`) for reapresentado, o serviço revoga **todas** as sessões ativas do usuário (`revoke_reason = 'reuse_detected'`) e emite o evento crítico `auth.session.refresh_reuse_detected`; além disso, remover ou sair de uma organização revoga imediatamente as sessões daquele usuário no tenant (`membership_removed`).
  - Proteção contra SSRF e *open redirect*: `DnsUrlGuard` bloqueia IPs privados/reservados na criação e novamente no worker (mitigando *DNS rebinding*), enquanto [`safeCheckoutRedirect`](../apps/web/src/lib/checkout-url.ts#L10) na web valida que o redirecionamento do Checkout Pro aponte apenas para `https` em domínio do Mercado Pago ou para a rota simulada local.
