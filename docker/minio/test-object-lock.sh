#!/bin/sh
# Prova que as provas são imutáveis (#26): roda contra um MinIO preparado pelo init.sh.
# Usado por `make storage-test-lock`, localmente e no CI. Sai com erro no primeiro
# comportamento inesperado.
set -eu

: "${MINIO_URL:=http://minio:9000}"
: "${MINIO_ROOT_USER:?}" "${MINIO_ROOT_PASSWORD:?}" "${STORAGE_S3_ACCESS_KEY:?}" "${STORAGE_S3_SECRET_KEY:?}"
B=evidences
KEY="teste/$(date +%s)-$$/prova.txt"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

mc alias set root "$MINIO_URL" "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null
mc alias set svc "$MINIO_URL" "$STORAGE_S3_ACCESS_KEY" "$STORAGE_S3_SECRET_KEY" >/dev/null
mc alias set anon "$MINIO_URL" "" "" >/dev/null

ok() { echo "  ok   $*"; }
fail() { echo "  FALHOU $*" >&2; exit 1; }
# Espera que o comando seja NEGADO. Não basta falhar: a mensagem precisa ser de negação
# (falta de permissão ou trava WORM), senão um erro de sintaxe passaria como "negado".
DENIED='Access Denied|WORM protected|Insufficient permissions'
must_fail() {
  desc=$1; shift
  if out=$("$@" 2>&1); then fail "$desc (deveria ter sido negado)"; fi
  printf '%s' "$out" | grep -Eq "$DENIED" || fail "$desc: falhou por outro motivo: $out"
  ok "$desc: negado"
}

echo "Object Lock do bucket $B"
mc retention info --default "root/$B" | grep -q COMPLIANCE || fail "retenção padrão não é COMPLIANCE"
ok "retenção padrão COMPLIANCE"

echo "Serviço de armazenamento (storage-svc)"
printf 'versao-1' > "$TMP/v1"
mc cp -q "$TMP/v1" "svc/$B/$KEY" >/dev/null || fail "storage-svc não conseguiu gravar"
ok "grava a prova"
V1=$(mc stat --json "svc/$B/$KEY" | sed -n 's/.*"versionID":"\([^"]*\)".*/\1/p')
[ -n "$V1" ] || fail "objeto sem versionID (versionamento desligado?)"
mc cat "svc/$B/$KEY" | grep -qx 'versao-1' || fail "storage-svc não conseguiu ler"
ok "lê a prova (versão $V1)"
must_fail "storage-svc apaga a prova" mc rm "svc/$B/$KEY"
must_fail "storage-svc apaga a versão travada" mc rm --version-id "$V1" "svc/$B/$KEY"
must_fail "storage-svc afrouxa a trava para GOVERNANCE" mc retention set --version-id "$V1" GOVERNANCE 1d "svc/$B/$KEY"
must_fail "storage-svc cria outro bucket" mc mb "svc/outro-bucket-$$"

echo "Sobrescrita: a versão travada continua intacta"
printf 'versao-2' > "$TMP/v2"
mc cp -q "$TMP/v2" "svc/$B/$KEY" >/dev/null || fail "segunda gravação falhou"
mc cat --version-id "$V1" "root/$B/$KEY" | grep -qx 'versao-1' || fail "a versão original mudou"
ok "a gravação nova vira outra versão; a original segue igual"

echo "Nem o root apaga antes do fim da retenção (COMPLIANCE)"
must_fail "root apaga a versão travada" mc rm --version-id "$V1" "root/$B/$KEY"
must_fail "root apaga com bypass de governança" mc rm --bypass --version-id "$V1" "root/$B/$KEY"
must_fail "root afrouxa a trava para GOVERNANCE" mc retention set --version-id "$V1" GOVERNANCE 1d "root/$B/$KEY"
must_fail "root desliga a retenção" mc retention clear --version-id "$V1" "root/$B/$KEY"
mc cat --version-id "$V1" "root/$B/$KEY" | grep -qx 'versao-1' || fail "a versão travada sumiu"
ok "a versão travada continua lá"

echo "Bucket privado"
must_fail "leitura anônima" mc cat "anon/$B/$KEY"

echo "Tudo certo: as provas são imutáveis."
