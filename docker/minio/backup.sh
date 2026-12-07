#!/bin/sh
# Espelha o bucket das provas num segundo destino S3 (#26, RNF04). Agendado por cron
# fora do compose (ver README, "Object Storage"). Só copia: nunca apaga no destino, para
# um erro na origem não se propagar para o backup.
set -eu

: "${MINIO_URL:=http://minio:9000}"
: "${MINIO_ROOT_USER:?}" "${MINIO_ROOT_PASSWORD:?}"
: "${BACKUP_S3_URL:?defina BACKUP_S3_URL (ex.: https://s3.outro-provedor.com)}"
: "${BACKUP_S3_ACCESS_KEY:?defina BACKUP_S3_ACCESS_KEY}"
: "${BACKUP_S3_SECRET_KEY:?defina BACKUP_S3_SECRET_KEY}"
: "${BACKUP_S3_BUCKET:?defina BACKUP_S3_BUCKET}"

mc alias set origem "$MINIO_URL" "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null
mc alias set backup "$BACKUP_S3_URL" "$BACKUP_S3_ACCESS_KEY" "$BACKUP_S3_SECRET_KEY" >/dev/null

mc mirror --preserve origem/evidences "backup/$BACKUP_S3_BUCKET/evidences"
echo "backup.sh: evidences espelhado em $BACKUP_S3_URL/$BACKUP_S3_BUCKET/evidences"
