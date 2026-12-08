# Deploy local no minikube (notebook Ubuntu 24.04)

O stack completo do `docker-compose.yml` rodando num Kubernetes de um nó só (minikube),
acessível de qualquer rede pelo Tailscale, e atualizado sozinho a cada push na `main`.

```
 celular / PC do time (4G,                  notebook (Ubuntu 24.04, em qualquer rede)
 faculdade, outra casa…)          ┌──────────────────────────────────────────────────────┐
 https://veriditi.tailXXXX.ts.net │ tailscale0 (100.x.y.z)                               │
        ══ túnel WireGuard ══════▶│ :443  socat ──▶ nó do minikube (container 192.168.49.2) │
                                  │                  ingress-nginx (TLS)                 │
                                  │                     ├── /         ──▶ web:3000       │
                                  │                     └── /mailpit  ──▶ mailpit:8025   │
                                  │                  web ──▶ gateway ──▶ auth, payment,  │
                                  │                       storage, capture, monitoring…  │
                                  │                  mysql · redis · minio (PVCs)        │
                                  │                                                      │
 GitHub (push na main) ◀── poll ──│ runner self-hosted ──▶ deploy.sh                     │
                                  └──────────────────────────────────────────────────────┘
```

## O que tem aqui

| Arquivo | Para quê |
|---|---|
| `setup-host.sh` | Prepara o notebook uma vez: Docker, kubectl, minikube, Tailscale, segredos, HTTPS, exposição, início no boot |
| `renew-cert.sh` | Renova o certificado HTTPS do Tailscale e atualiza o Secret do Ingress (timer diário) |
| `deploy.sh` | Builda as imagens e aplica tudo, na ordem certa. Usado à mão e pelo CD |
| `k8s/infra/` | MySQL, Redis, MinIO (StatefulSets com disco) e Mailpit |
| `k8s/jobs/` | Bucket do MinIO e `alembic upgrade head` de cada serviço |
| `k8s/apps/` | Os 7 serviços, o worker de captura, a web e o Ingress |
| `../../.github/workflows/cd.yml` | Dispara o `deploy.sh` no notebook depois que o CI da `main` passa |

## Passo a passo

### 0. Antes de começar

- Notebook com Ubuntu 24.04, **8 GB de RAM** (o cluster usa até 4 GB por padrão) e uns 30 GB livres.
  Com 8 GB fica apertado se o notebook também é a máquina de desenvolvimento: não rode o
  `make up` (compose) junto com o minikube, e considere `CAPTURE_CONCURRENCY=1` no `.env` do deploy.
- Uma conta no [Tailscale](https://tailscale.com) (gratuita para uso não comercial, até 6
  usuários). No painel, em [DNS](https://login.tailscale.com/admin/dns): **MagicDNS ligado** e,
  em *HTTPS Certificates*, **Enable HTTPS**. Isso publica o nome das máquinas num log público
  de certificados (o conteúdo da rede continua privado).

```bash
git clone https://github.com/Jaedsonn/Veridit.git ~/Veridit
```

```bash
cd ~/Veridit && bash deploy/minikube/setup-host.sh
```

Na primeira vez ele instala o Docker, te coloca no grupo `docker` e para. Saia da sessão,
entre de novo e rode o mesmo comando: ele continua de onde parou. Na etapa do Tailscale ele
mostra um link de login: abra no navegador e entre com a conta dona da tailnet.

### 1. Docker e minikube: o que é o "cluster"

O minikube com `--driver=docker` cria **um container** que finge ser uma máquina
(o "nó"). Dentro dele rodam o Kubernetes e um segundo Docker, onde ficam os pods do
Veriditi. Por isso:

- `docker ps` no notebook mostra só **um** container, o `minikube`;
- os containers do Veriditi aparecem com `kubectl -n veriditi get pods`;
- o nó tem um IP numa rede interna (`minikube ip`, normalmente `192.168.49.2`) que **só o
  notebook enxerga**. Outro dispositivo não chega nele diretamente (é isso que as etapas
  5 e 6 resolvem).

CPU, RAM e disco são definidos na criação (`MINIKUBE_CPUS`, `MINIKUBE_MEMORY`,
`MINIKUBE_DISK`). Para mudar depois: `minikube delete` (apaga os dados!) e rodar de novo.

### 2. Do compose para o Kubernetes: a tradução

| No compose | No Kubernetes | Por quê |
|---|---|---|
| `services.mysql` + volume | `StatefulSet` + `PersistentVolumeClaim` | Identidade e disco estáveis: o pod reinicia e o disco continua lá |
| `services.auth` | `Deployment` + `Service` | O Deployment mantém o pod rodando e faz rolling update; o Service dá o nome DNS `auth` (igual à rede do compose, então `http://auth:8000` continua valendo) |
| `auth-migrate` + `depends_on: service_completed_successfully` | `Job` + o `deploy.sh` esperando ele terminar | Kubernetes não tem `depends_on`: a ordem é garantida pelo script (infra → jobs → apps) e pelas probes |
| `healthcheck` | `readinessProbe` / `livenessProbe` | readiness: só recebe tráfego quando `/health/ready` responde; liveness: reinicia se `/health/live` falhar |
| `.env` | `Secret` `veriditi-env` | Cada pod pega só as chaves que usa (`secretKeyRef`), com o mesmo mapeamento do compose (ex.: `AUTH_DB_PASSWORD` vira `DB_PASSWORD` no auth) |
| `shm_size: 1gb` do worker | `emptyDir` em memória montado em `/dev/shm` | O Chromium precisa de memória compartilhada |
| `ports: 127.0.0.1:3000:3000` | `Ingress` | Uma entrada só (HTTPS), roteando por caminho |
| `build:` | `docker build` dentro do minikube | Ver etapa 3 |

### 3. Imagens sem registry

O `deploy.sh` roda `eval $(minikube docker-env)`: a partir daí o comando `docker` do
terminal conversa com o **Docker de dentro do nó**. As imagens são buildadas direto onde o
Kubernetes vai procurá-las, e os manifests usam `imagePullPolicy: IfNotPresent` (não tenta
baixar de lugar nenhum). Sem Docker Hub, sem GHCR, sem credencial.

Cada deploy usa o commit como tag (`veriditi-auth:a1b2c3d`). Mudar a tag no Deployment é o
que dispara o rolling update: o Kubernetes sobe o pod novo, espera a readiness passar e
só então derruba o antigo. O MinIO é exceção: a tag é o hash da pasta `docker/minio`, então
ele só é recompilado (demora) quando essa pasta muda.

### 4. Segredos

O `setup-host.sh` cria `~/.config/veriditi/minikube.env` (fora do repositório, `chmod 600`):

- parte do `.env.example`;
- troca toda senha `change-me-*` por uma aleatória;
- gera o par RS256 do JWT e as chaves do CPF e do MFA com o mesmo `scripts/jwt_keys.py` do `make keys`;
- `WEB_URL=https://<nome-tailscale>` (links dos e-mails) e `TEMPLATE_PREVIEW=false`.

A cada deploy esse arquivo vira o Secret `veriditi-env`. **Faça backup dele**: sem
`CPF_ENCRYPTION_KEY`/`MFA_ENCRYPTION_KEY` os dados cifrados no banco ficam ilegíveis.

Para mudar um valor: edite o arquivo e rode `bash deploy/minikube/deploy.sh` (ou o botão
*Run workflow* do CD). O script percebe que o Secret mudou e reinicia os serviços.
Exceção: **senhas do MySQL** só são aplicadas com o volume vazio (igual ao compose); com
o banco já criado, rode o `02-service-users.sh` dentro do pod:

```bash
kubectl -n veriditi exec mysql-0 -- bash /docker-entrypoint-initdb.d/02-service-users.sh
```

### 5. Tailscale: acesso de qualquer rede

O Tailscale é uma VPN em malha: cada dispositivo do time instala o app, entra na mesma
conta (a *tailnet*) e passa a falar direto com os outros por um túnel WireGuard cifrado,
como se estivessem na mesma Wi-Fi, estejam onde estiverem. Ele atravessa roteador e
CGNAT sozinho, sem abrir porta.

- O notebook ganha um IP fixo `100.x.y.z` e um nome fixo, `veriditi.<tailnet>.ts.net`
  (MagicDNS), que **não mudam** quando ele troca de rede.
- O site só é visível para quem está na tailnet: nada fica exposto na internet.
- `tailscale up --ssh` liga o **Tailscale SSH**: de qualquer dispositivo da tailnet,
  `ssh <usuario>@veriditi` entra no notebook, sem porta 22 aberta e sem gerenciar chaves
  (quem pode entrar é definido pelas regras de acesso no painel do Tailscale).

Para cada pessoa do time: instalar o Tailscale (celular, Windows, macOS, Linux) e entrar
na tailnet (convite em *Users → Invite users* no painel). Para mostrar o sistema a alguém
**sem** o app (uma banca, por exemplo), o Tailscale tem o *Funnel*, que publica o serviço na
internet pelo mesmo nome; não está configurado aqui porque deixaria o site público.

### 6. HTTPS e exposição

**Por que HTTPS é obrigatório:** os cookies de sessão da web são `Secure` em produção
(`apps/web/src/lib/tokens.ts`), e o navegador **só guarda cookie Secure em HTTPS** (ou em
`localhost`). Por `http://` o login não "pegaria".

**Certificado:** o `renew-cert.sh` roda `tailscale cert`, que emite um certificado Let's
Encrypt **válido** para o nome `.ts.net` (sem aviso no navegador), e o grava no Secret
`veriditi-tls`, configurado como certificado padrão do ingress-nginx. Ele vale 90 dias; o
timer `veriditi-cert` roda todo dia e renova quando faltam menos de 30.

**Exposição:** o Ingress roda no nó (`192.168.49.2:80/443`), que só o notebook alcança. Dois
serviços do systemd (`veriditi-expose-80` e `-443`) rodam `socat` escutando **só no IP
Tailscale** do notebook e repassando para o nó. Quem está na mesma Wi-Fi mas fora da
tailnet não acessa. Se o `ufw` estiver ativo, libera 80/443 só na interface `tailscale0`.

Por que não `minikube start --listen-address=0.0.0.0`? Porque isso expõe também a API do
Kubernetes e o SSH do nó. Com o socat, só 80/443 saem, e só para a tailnet.

Acesso: `https://veriditi.<tailnet>.ts.net` e `https://veriditi.<tailnet>.ts.net/mailpit/`.

> Limitação: atrás do socat, o gateway vê o IP do notebook como origem de todas as
> requisições (afeta os logs e qualquer controle por IP). Para um deploy local é aceitável.

### 7. Primeiro deploy

```bash
bash deploy/minikube/deploy.sh
```

A primeira vez demora (compila o MinIO, baixa o Chromium do worker, cria o banco). Depois
é só o que mudou. Para acompanhar:

```bash
kubectl -n veriditi get pods -w
```

## CD: push na main → atualização no notebook

### Como funciona

1. Push (ou merge de PR) na `main` → o **CI** roda nos runners do GitHub.
2. Quando o CI termina com sucesso, o evento `workflow_run` dispara o **CD** (`.github/workflows/cd.yml`).
3. O job do CD pede um runner com o label `veriditi-minikube`: o **runner self-hosted** do
   notebook. Ele faz checkout exatamente do commit que o CI aprovou e roda o `deploy.sh`.
4. O rolling update troca os pods sem derrubar o site; se a readiness do pod novo não
   passar, o antigo continua no ar e o job falha (aparece vermelho na aba Actions).

O runner abre uma conexão **de saída** para o GitHub e fica esperando trabalho: não
precisa de porta aberta, IP fixo nem DNS.

### Instalar o runner (uma vez)

1. No GitHub: **Settings → Actions → Runners → New self-hosted runner → Linux**. A página
   mostra os comandos com um token temporário. Rode-os no notebook, **como seu usuário**
   (não root), numa pasta como `~/actions-runner`.
2. No `./config.sh`, quando perguntar labels adicionais, responda: `veriditi-minikube`.
3. Instale como serviço, para sobreviver a reboots:

   ```bash
   cd ~/actions-runner && sudo ./svc.sh install "$USER" && sudo ./svc.sh start
   ```

O serviço roda como seu usuário, que tem acesso ao Docker e ao `~/.kube` do minikube: é
isso que permite ao job rodar `minikube`, `docker` e `kubectl`.

### Segurança (repositório público)

Um runner self-hosted executa o código do workflow **no notebook**. Num repositório
público, alguém poderia abrir um PR de fork com um workflow pedindo `runs-on:
veriditi-minikube`. Proteções:

- O `cd.yml` só dispara por `workflow_run` (sempre o código da `main`) e por botão manual.
- **Obrigatório:** em **Settings → Actions → General → Fork pull request workflows**,
  marque *Require approval for all external contributors*. Assim nenhum workflow de fork
  roda sem você aprovar.
- Opcional: em **Settings → Environments → minikube**, adicione você como *required
  reviewer* para aprovar cada deploy manualmente.

### Testar o CD

Faça um commit qualquer na `main`. Na aba **Actions**: o CI roda, depois o CD aparece com
o job `deploy` rodando no runner do notebook. Para redeployar sem commit: aba Actions →
CD → *Run workflow*.

## Operação do dia a dia

```bash
kubectl -n veriditi get pods                          # estado
kubectl -n veriditi logs deploy/auth -f               # logs de um serviço
kubectl -n veriditi logs deploy/capture-worker -f
kubectl -n veriditi rollout undo deployment/web       # volta a versão anterior de um serviço
kubectl -n veriditi exec -it mysql-0 -- mysql -uroot -p veriditi
kubectl top pods -n veriditi                          # consumo de CPU/RAM
minikube dashboard                                    # painel web (no próprio notebook)
```

Dados (MySQL, MinIO, Redis) ficam nos PVCs, dentro do container do minikube: sobrevivem a
`minikube stop/start`, reboots e deploys. **`minikube delete` apaga tudo.**

## Problemas comuns

| Sintoma | Causa provável |
|---|---|
| Outro dispositivo não abre a página | Dispositivo fora da tailnet (app desligado?), `tailscale status` no notebook, ou `systemctl status veriditi-expose-443` parado |
| Aviso de certificado / expirado | `sudo systemctl start veriditi-cert` e `journalctl -u veriditi-cert`; confira se *Enable HTTPS* está ligado no painel |
| `ssh` pelo Tailscale recusado | Regras de SSH em *Access controls* no painel do Tailscale |
| Login não persiste | Acessando por `http://` em vez de `https://` |
| Pod em `ErrImageNeverPull`/`ImagePullBackOff` | Imagem não está no Docker do minikube: rode o `deploy.sh` de novo |
| Pod em `OOMKilled` | Pouca RAM: aumente o `limits.memory` no manifest ou o `MINIKUBE_MEMORY` |
| Job de migration falhando | `kubectl -n veriditi logs job/auth-migrate` |
| CD fica "Queued" | Runner offline: `sudo ~/actions-runner/svc.sh status` |
