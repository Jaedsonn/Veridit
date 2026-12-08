# ADR-030 – Verificação da inscrição na OAB

- Status: Proposta
- Data: 2026-12-06
- Afeta: ADR-001 (auditabilidade), ADR-002 (segurança), ADR-024 (dados pessoais)

## Contexto

Desde a #60, o advogado informa no cadastro o número, a UF e a categoria da inscrição na OAB (RF22), e o sistema confere só o formato. A #64 pede que a inscrição seja conferida no Cadastro Nacional dos Advogados (CNA) e que a interface diga "verificada" só quando ela tiver sido de fato conferida.

O que as fontes dizem (consultadas em 2026-12-06; **não é parecer jurídico**):

- **Provimento 95/2000 do CFOAB** (arts. 1, 3 e 4): o CNA é mantido pelo Conselho Federal, a consulta é individual, por telefone ou internet, e é **vedado fornecer o cadastro a terceiros**, no todo ou em parte. <https://www.oab.org.br/leisnormas/legislacao/provimentos/95-2000>
- **API oficial do CNA:** não encontrada, nem termo de uso de API publicado pela OAB. Tribunais acessam por termo de cooperação com o CNJ, que proíbe replicar os dados (<https://cnj.jus.br/wp-content/uploads/2021/08/tcot-110-2021.pdf>).
- **API de terceiro:** existe ao menos uma comercial (DirectD, consulta por nome). Proveniência e base legal **não verificadas**.
- **Lei 8.906/1994** (<https://www.planalto.gov.br/ccivil_03/leis/l8906.htm>):
  - art. 10: a inscrição **principal** é na seccional do domicílio profissional;
  - art. 10 §2º: a **suplementar** é "além da principal", onde a atuação é habitual;
  - art. 10 §3º: mudar o domicílio para outra UF é **transferência**;
  - art. 10 §4º: vício na principal suspende a suplementar;
  - arts. 11 e 12: cancelamento e licenciamento são situações da inscrição, não categorias.
- **Provimento 178/2017** (art. 4º): na transferência, a seccional de destino mantém a data da primeira inscrição. <https://www.oab.org.br/leisnormas/legislacao/provimentos/178-2017>
- **"Inscrição transitória"**: não encontrada na Lei, no Regulamento Geral nem nos tipos de inscrição do CNA.

## Decisão

1. **Conferência manual por um operador da plataforma.** O operador abre a consulta pública individual do CNA para a inscrição que a própria pessoa informou, ou confere um documento enviado por ela, e registra o resultado pela CLI do auth:

   ```
   uv run python -m auth_service.cli oab-review --registration-id N --decision verified|rejected \
     --inscribed-at AAAA-MM-DD --situation active|suspended|licensed|cancelled|transferred \
     --operator <id> --evidence-kind cna_public_lookup|document --evidence "<referência>"
   ```

   - A CLI roda no container do auth, com o usuário de runtime (`auth_svc`), sem rota HTTP: o `X-Internal-Token` não diz qual pessoa revisou.
   - A transferência de seccional também é do operador (`oab-transfer`): encerra a principal de origem com a situação `transferred` e cria a principal de destino já verificada, com a data da primeira inscrição.
2. **Sem scraping e sem API de terceiro.** O scraping seria reuso automatizado de um cadastro cujo fornecimento a terceiros o Provimento 95/2000 veda; contornar CAPTCHA é inaceitável. A API de terceiro não tem base legal verificada.
3. **Guardamos só o resultado da conferência da inscrição da pessoa:** `status` (`pending`, `verified`, `rejected`), a situação com histórico (`oab_situation_periods`), `inscribed_at` e `verified_at`. Nunca listas ou cópias do CNA.
4. **Auditoria:** `auth.oab.verified`, `auth.oab.rejected` e `auth.oab.transferred` com `metadata = {operator, evidence_kind, evidence_ref, situation}`. A `evidence_ref` é uma referência (protocolo, data da consulta, nome do arquivo), não o conteúdo: a CLI e o caso de uso aceitam até 80 caracteres de `[A-Za-z0-9 ._:/#-]` e recusam CPF e sequências de 9 ou mais dígitos. Sem acento, vírgula nem `@`, não dá para colar nome, e-mail ou trecho da tela do CNA (`parse_evidence_ref` em `use_cases/oab_registrations.py`). A inscrição nova do advogado gera `auth.oab.registration_added` só com UF e categoria.
5. **Selo na interface:** "Verificada no CNA" só com `status = verified`, situação `active` e categoria `principal` ou `suplementar`. Verificada em outra situação mostra a situação ("Suspensa", "Licenciada", "Cancelada", "Transferida"); `pending` mostra "Aguardando conferência no CNA"; `rejected`, "Não confirmada".
6. **Número informado por outra conta** entra como reivindicação pendente (D-U6). O banco só impede duas inscrições **verificadas** com o mesmo número, UF e categoria; quem decide qual conta é a dona é o operador.

## Consequências (positivas / negativas)

- (+) Nenhum acesso automatizado ao CNA e nenhuma cópia do cadastro: o risco frente ao Provimento 95/2000 fica no menor nível possível sem convênio.
- (+) Cada decisão tem autor e evidência na auditoria (ADR-001).
- (+) A situação tem histórico: suspensão e reativação não apagam o passado, o que a prova da captura (#29/#109) vai precisar.
- (−) A conferência depende de uma pessoa: o tempo até `verified` não tem SLA e não escala com o volume de cadastros.
- (−) A situação no CNA muda sem aviso (suspensão, cancelamento); só uma nova conferência atualiza a nossa. Não há reconferência periódica nesta versão.
- (−) O operador é identificado por um texto livre na CLI, sem login próprio; a confiança vem do acesso ao container.
- (−) Vício na principal suspende a suplementar (art. 10 §4º), mas a CLI só **avisa**; o operador revisa cada suplementar.

## Alternativas consideradas

- **Scraping da consulta pública do CNA:** automatiza a conferência, mas é o reuso que o Provimento 95/2000 veda, e quebra a cada mudança do site. Rejeitada.
- **API comercial de terceiro:** automatiza, mas a origem dos dados e a base legal não foram verificadas, e o CPF ou o nome iriam para um terceiro. Rejeitada.
- **Rota interna `POST /internal/oab-registrations/{id}/review`** com `X-Internal-Token`: mais fácil de integrar a um painel, mas perde quem revisou. Rejeitada nesta versão; volta junto com um painel de operador autenticado.
- **Convênio com o CFOAB:** a alternativa futura recomendada, se houver volume que justifique. Fora do escopo do projeto.

## Implementação

- #64: CLI em `services/auth/src/auth_service/cli.py`; casos de uso em `use_cases/oab_registrations.py`; repositório `SqlAlchemyOabRegistrationRepository` em `adapters/repositories.py`; migration `0009` (reivindicação e `transferred`, `docs/banco-de-dados.md` §5.13); `POST/GET /me/oab-registrations` e a rota no gateway; selo em `apps/web/src/lib/validation/oab.ts`.
- Pendente: painel de operador autenticado; reconferência periódica; contract de `users.oab_*` (D-U7).

## Aceite da equipe arquiteta

| Integrante | Evidência |
|---|---|
| | |
