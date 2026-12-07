# ADR-019 – MinIO (compatível com S3, com Object Lock) como Object Storage

- Status: Aceita
- Data: 2026-11-12
- Afeta: ADR-004 (recuperabilidade), ADR-010 (divisão dos bancos de dados)

## Contexto

A ADR-010 decide guardar vídeos e fotos num *object storage* "com acesso via API", e a seção 4.1 exige que as capturas fiquem armazenadas "de forma imutável", acessadas só pelo serviço de armazenamento. O documento não define o produto nem como a imutabilidade é garantida.

## Desvio em relação ao documento original

- **Previsto:** um Object Storage imutável, acessado só pelo armazenamento (seção 4.1; ADR-010).
- **No repositório:** serviço `minio` e job `minio-init` no `docker-compose.yml` (#26). A imagem é compilada do código oficial em `docker/minio/Dockerfile`; o `init.sh` cria o bucket e o usuário do armazenamento, e o `test-object-lock.sh` prova a imutabilidade (`make storage-test-lock`, também no CI). O plano dos buckets está em `docs/banco-de-dados.md`, seção 8.
- **Motivação:** imutabilidade garantida pelo próprio armazenamento, API padrão S3 e execução local em Docker, sem conta em nuvem.

## Decisão

Usar **MinIO** como Object Storage:

- bucket `evidences` com **Object Lock em modo COMPLIANCE** e retenção `EVIDENCE_RETENTION_DAYS` (padrão: 5 anos). Nem o administrador consegue apagar ou sobrescrever um objeto antes do prazo;
- acesso pela API S3, com credenciais exclusivas do serviço de armazenamento;
- o MySQL guarda só os metadados (`object_key`, `version_id`, `sha256`, `size_bytes`). Blob no MySQL é proibido;
- backup diário para fora da máquina (#37).

## Consequências (positivas / negativas)

- (+) Imutabilidade das provas imposta pelo storage, não só pela aplicação (ADR-004).
- (+) API S3: trocar por AWS S3 ou outro provedor compatível no futuro exige pouca mudança.
- (+) Roda localmente e no mesmo `docker compose` do restante.
- (−) Self-hosted: disco, disponibilidade e backup ficam a cargo da equipe.
- (−) COMPLIANCE impede apagar uma prova antes do prazo, inclusive a pedido do titular. Isso é coerente com a regra "provas nunca são apagadas" de `docs/banco-de-dados.md` (seção 9), mas o prazo de retenção precisa ser validado com a equipe à luz da LGPD.
- (−) Object Lock precisa ser habilitado na criação do bucket; não dá para ativar depois.
- (−) O projeto MinIO foi arquivado e não recebe mais correções, nem de segurança (ver "Implementação"). O risco fica limitado porque o MinIO só é acessado pela rede interna, pelo serviço de armazenamento, mas a troca por outro storage compatível com S3 e com Object Lock deve ser reavaliada antes da produção.

## Implementação (#26)

- **Imagem:** o projeto MinIO foi arquivado no GitHub e as imagens oficiais deixaram de ser distribuídas (`minio/minio` saiu do Docker Hub; o quay.io passou a exigir login). Para não depender de imagens recompiladas por terceiros, `docker/minio/Dockerfile` compila o servidor (`RELEASE.2025-10-15T17-29-55Z`) e o `mc` (`RELEASE.2025-08-13T08-35-41Z`) do repositório oficial e confere o commit de cada tag. A escolha foi do dono do produto na #26, entre manter o MinIO compilado, usar uma imagem de terceiros ou trocar de storage.
- **Retenção:** Object Lock em modo **COMPLIANCE**, padrão do bucket `evidences`, com `EVIDENCE_RETENTION_DAYS` dias (1 em dev, 1825 em produção). GOVERNANCE foi descartado: ele deixa um usuário com `s3:BypassGovernanceRetention` apagar a prova, o que tira o valor probatório.
- **Acesso:** bucket privado; o usuário `storage-svc` tem a policy `docker/minio/policies/storage-svc.json`, que permite gravar, ler e listar e nega explicitamente apagar, alterar a retenção, o legal hold, o versionamento e a policy do bucket. Download por URL pré-assinada de `EVIDENCE_PRESIGNED_TTL_SECONDS` (300 s) ou pelo próprio armazenamento.
- **Backup:** `make backup-evidences` (`mc mirror`, sem apagar no destino) para um segundo provedor S3, agendado por cron (README, "Object Storage").

## Alternativas consideradas

- **AWS S3 (ou GCS) com Object Lock:** gerenciado e mais durável, mas exige conta e custo, e não roda offline no desenvolvimento.
- **Sistema de arquivos local:** sem imutabilidade garantida nem API.
- **Blob no MySQL:** contraria a ADR-010 e incha o banco e os backups.

## Aceite da equipe arquiteta

| Integrante | Evidência |
|---|---|
| Beatriz Marques dos Santos | Aprovação pelo WhatsApp |
| Danielle Santos de Souza | Aprovação pelo WhatsApp |
| Giovanna Ferrúcio Farani | Aprovação pelo WhatsApp |
| Luiz Antony Duarte Ribeiro | Aprovação pelo WhatsApp |
