#!/usr/bin/env bash
# Builda as imagens e aplica o Veriditi no minikube. Usado à mão e pelo CD (.github/workflows/cd.yml)
#
#   bash deploy/minikube/deploy.sh            # tag = commit atual (git rev-parse --short HEAD)
#   bash deploy/minikube/deploy.sh <tag>
#
# Ordem (a mesma do depends_on do compose):
#   1. imagens   - docker build e entrega ao minikube (sem registry)
#   2. segredos  - Secret veriditi-env a partir de ~/.config/veriditi/minikube.env
#   3. infra     - MySQL, Redis, Mailpit, MinIO; espera ficarem prontos
#   4. jobs      - bucket do MinIO e migrations de cada serviço; espera terminarem
#   5. apps      - serviços, worker, web e Ingress; espera o rolling update
set -euo pipefail

REPO=$(cd "$(dirname "$0")/../.." && pwd)
K8S=$REPO/deploy/minikube/k8s
NS=veriditi
ENV_FILE=${VERIDITI_ENV_FILE:-$HOME/.config/veriditi/minikube.env}
TAG=${1:-$(git -C "$REPO" rev-parse --short HEAD)}
# O MinIO é compilado do código-fonte (lento) e quase nunca muda: a tag é o hash da pasta
# docker/minio no git, então ele só é rebuildado e reiniciado quando a pasta muda
MINIO_TAG=$(git -C "$REPO" rev-parse --short HEAD:docker/minio)

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
render() { sed -e "s/__IMAGE_TAG__/$TAG/g" -e "s/__MINIO_TAG__/$MINIO_TAG/g" "$1"; }
apply_dir() { for f in "$1"/*.yaml; do render "$f" | kubectl apply -f -; done; }

[ -f "$ENV_FILE" ] || { echo "$ENV_FILE não existe: rode deploy/minikube/setup-host.sh" >&2; exit 1; }
free_gb=$(df -BG --output=avail /var/lib/docker 2>/dev/null | tail -1 | tr -dc 0-9)
if [ "${free_gb:-99}" -lt 5 ]; then
  echo "Disco quase cheio (${free_gb}G livres): docker builder prune -f && docker image prune -f" >&2
  exit 1
fi
minikube status || { echo "minikube não está saudável (saída acima): minikube start" >&2; exit 1; }
RUNTIME=$(kubectl get node -o jsonpath='{.items[0].status.nodeInfo.containerRuntimeVersion}')
echo "Deploy da tag $TAG (MinIO $MINIO_TAG)"

# --- 1. Imagens ---------------------------------------------------------------------------
PREV_TAG=$(kubectl -n $NS get deployment auth -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null | cut -d: -f2 || true)
export DOCKER_BUILDKIT=1
# Dois jeitos de pôr a imagem onde o Kubernetes procura (imagePullPolicy: IfNotPresent):
#  - runtime docker: `minikube docker-env` aponta o `docker` deste terminal para o daemon
#    dentro do nó, e o build já nasce lá (mais rápido);
#  - runtime containerd (padrão do minikube novo): builda no Docker do notebook e copia
#    com `minikube image load` (mais lento: exporta cada imagem e importa no nó)
if [[ $RUNTIME == docker://* ]]; then
  step "1/5 Build das imagens no Docker do minikube"
  eval "$(minikube docker-env --shell bash)"
  LOAD=0
else
  step "1/5 Build das imagens no Docker do notebook (runtime ${RUNTIME%%:*} no minikube)"
  LOAD=1
fi
in_cluster() { # imagem:tag já está no nó?
  if [ $LOAD = 1 ]; then minikube image ls --format short | grep -q "/$1\$"
  else docker image inspect "$1" >/dev/null 2>&1; fi
}
built=()
build() { # nome dockerfile [target]
  echo "-- veriditi-$1:$TAG"
  docker build -q -t "veriditi-$1:$TAG" -f "$REPO/$2" ${3:+--target "$3"} "$REPO" >/dev/null
  built+=("veriditi-$1:$TAG")
}
if ! in_cluster "veriditi-minio:$MINIO_TAG"; then
  echo "-- veriditi-minio:$MINIO_TAG (compila do código-fonte, demora na 1ª vez)"
  docker build -q -t "veriditi-minio:$MINIO_TAG" "$REPO/docker/minio" >/dev/null
  built+=("veriditi-minio:$MINIO_TAG")
fi
for svc in auth notification monitoring payment storage gateway; do
  build "$svc" "services/$svc/Dockerfile"
done
build capture services/capture/Dockerfile api
build capture-worker services/capture/Dockerfile worker
build web apps/web/Dockerfile
if [ $LOAD = 1 ]; then
  for img in "${built[@]}"; do
    echo "-- carregando $img no minikube"
    minikube image load "$img"
  done
fi

# --- 2. Segredos --------------------------------------------------------------------------
step "2/5 Secret veriditi-env e ConfigMap mysql-init"
# .env.example dá os padrões, o arquivo do notebook vence (como o compose_any do Makefile).
# O kubectl não tira aspas de --from-env-file, então o awk tira ('...' das chaves PEM)
merged=$(mktemp) && trap 'rm -f "$merged"' EXIT
awk '
  /^[A-Za-z_][A-Za-z0-9_]*=/ {
    k = substr($0, 1, index($0, "=") - 1); v = substr($0, index($0, "=") + 1)
    if (v ~ /^".*"$/ || v ~ /^\047.*\047$/) v = substr(v, 2, length(v) - 2)
    if (!(k in val)) order[++n] = k
    val[k] = v
  }
  END { for (i = 1; i <= n; i++) print order[i] "=" val[order[i]] }
' "$REPO/.env.example" "$ENV_FILE" > "$merged"
hash=$(sha256sum "$merged" | cut -c1-16)
old_hash=$(kubectl -n $NS get secret veriditi-env -o jsonpath='{.metadata.annotations.veriditi/hash}' 2>/dev/null || true)
kubectl -n $NS create secret generic veriditi-env --from-env-file="$merged" --dry-run=client -o yaml \
  | kubectl annotate --local -f - "veriditi/hash=$hash" -o yaml | kubectl apply -f -
kubectl -n $NS create configmap mysql-init --from-file="$REPO/docker/mysql/init" --dry-run=client -o yaml \
  | kubectl apply -f -

# --- 3. Infra -----------------------------------------------------------------------------
step "3/5 Infra: MySQL, Redis, Mailpit, MinIO"
apply_dir "$K8S/infra"
kubectl -n $NS rollout status statefulset/mysql --timeout=600s
kubectl -n $NS rollout status statefulset/redis --timeout=180s
kubectl -n $NS rollout status statefulset/minio --timeout=180s
kubectl -n $NS rollout status deployment/mailpit --timeout=180s

# --- 4. Jobs ------------------------------------------------------------------------------
step "4/5 Jobs: bucket do MinIO e migrations"
kubectl -n $NS delete job -l veriditi/stage=jobs --ignore-not-found --wait=true
apply_dir "$K8S/jobs"
if ! kubectl -n $NS wait --for=condition=complete job -l veriditi/stage=jobs --timeout=600s; then
  for j in $(kubectl -n $NS get job -l veriditi/stage=jobs -o name); do
    echo "--- $j"; kubectl -n $NS logs "$j" --tail=30 || true
  done
  exit 1
fi

# --- 5. Apps ------------------------------------------------------------------------------
step "5/5 Serviços, worker, web e Ingress"
apply_dir "$K8S/apps"
# Pods não releem Secret sozinhos: se ele mudou e a imagem não, reinicia na marra
if [ -n "$old_hash" ] && [ "$old_hash" != "$hash" ] && [ "$PREV_TAG" = "$TAG" ]; then
  # Senha do MySQL trocada não vale aqui: o init só roda com volume vazio (veja o README)
  echo "Segredos mudaram: reiniciando os serviços"
  kubectl -n $NS rollout restart deployment
fi
for d in $(kubectl -n $NS get deployment -o name); do
  kubectl -n $NS rollout status "$d" --timeout=300s
done

# Limpa imagens antigas, guardando a anterior para `kubectl rollout undo`
keep=":($TAG|${PREV_TAG:-none}|$MINIO_TAG)$"
docker images --format '{{.Repository}}:{{.Tag}}' | grep '^veriditi-' \
  | grep -vE "$keep" | xargs -r docker rmi >/dev/null 2>&1 || true
if [ $LOAD = 1 ]; then
  minikube image ls --format short | grep '/veriditi-' | grep -vE "$keep" \
    | xargs -r minikube image rm >/dev/null 2>&1 || true
fi
# Cache de build cresce a cada deploy (GBs) e enche o disco que o nó do minikube divide com o
# notebook; limita a 3GB (o mais recente fica, então o próximo build continua rápido)
docker builder prune -f --max-used-space 3GB >/dev/null 2>&1 || true

kubectl -n $NS get pods
echo
echo "Deploy $TAG concluído: $(grep -m1 '^WEB_URL=' "$merged" | cut -d= -f2-)"
