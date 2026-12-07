#!/bin/sh
# Prepara o Object Storage das provas (#26, ADR-019). Roda no container minio-init a cada
# `make up` e é idempotente: pode repetir sem efeito colateral.
#
# - bucket `evidences` com Object Lock (só pode ser ligado na criação do bucket);
# - retenção padrão COMPLIANCE de EVIDENCE_RETENTION_DAYS dias: nem o root apaga antes;
# - bucket privado (sem acesso anônimo);
# - usuário do serviço de armazenamento com a policy storage-svc (grava e lê, nunca apaga).
set -eu

: "${MINIO_URL:=http://minio:9000}"
: "${MINIO_ROOT_USER:?defina MINIO_ROOT_USER}"
: "${MINIO_ROOT_PASSWORD:?defina MINIO_ROOT_PASSWORD}"
: "${STORAGE_S3_ACCESS_KEY:?defina STORAGE_S3_ACCESS_KEY}"
: "${STORAGE_S3_SECRET_KEY:?defina STORAGE_S3_SECRET_KEY}"
: "${EVIDENCE_RETENTION_DAYS:=1825}"
BUCKET=evidences
POLICY=storage-svc
HERE=$(dirname "$0")

case "$EVIDENCE_RETENTION_DAYS" in
  '' | *[!0-9]* | 0) echo "init.sh: EVIDENCE_RETENTION_DAYS deve ser um inteiro >= 1" >&2; exit 1 ;;
esac

mc alias set veriditi "$MINIO_URL" "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null

if mc stat "veriditi/$BUCKET" >/dev/null 2>&1; then
  # Object Lock não pode ser ligado depois: um bucket antigo sem ele precisa ser recriado
  if ! mc retention info --default "veriditi/$BUCKET" >/dev/null 2>&1; then
    echo "init.sh: o bucket $BUCKET existe sem Object Lock; recrie o volume (make reset)" >&2
    exit 1
  fi
else
  mc mb --with-lock "veriditi/$BUCKET"
fi

mc retention set --default COMPLIANCE "${EVIDENCE_RETENTION_DAYS}d" "veriditi/$BUCKET"
mc anonymous set none "veriditi/$BUCKET" >/dev/null

# `policy create` atualiza a policy existente; `user add` troca a senha se o usuário já existe
mc admin policy create veriditi "$POLICY" "$HERE/policies/$POLICY.json" >/dev/null
mc admin user add veriditi "$STORAGE_S3_ACCESS_KEY" "$STORAGE_S3_SECRET_KEY" >/dev/null
if ! out=$(mc admin policy attach veriditi "$POLICY" --user "$STORAGE_S3_ACCESS_KEY" 2>&1); then
  case "$out" in
    *"already attached"* | *"already mapped"*) ;;
    *) echo "$out" >&2; exit 1 ;;
  esac
fi

echo "init.sh: $BUCKET com Object Lock COMPLIANCE de ${EVIDENCE_RETENTION_DAYS} dia(s); usuário $STORAGE_S3_ACCESS_KEY com a policy $POLICY"
