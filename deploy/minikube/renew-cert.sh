#!/usr/bin/env bash
# Pede ao Tailscale o certificado HTTPS (Let's Encrypt) do nome do notebook na tailnet e o
# grava no Secret veriditi/veriditi-tls, que o ingress-nginx usa como certificado padrão.
#
# Roda no setup-host.sh e todo dia pelo timer veriditi-cert. O --min-validity faz o
# `tailscale cert` devolver o certificado em cache enquanto ele ainda vale 30+ dias, então
# na prática só renova perto do fim dos 90 dias. O ingress-nginx relê o Secret sozinho
set -euo pipefail

ENV_FILE=${VERIDITI_ENV_FILE:-$HOME/.config/veriditi/minikube.env}
CERT_DIR=$(dirname "$ENV_FILE")/tls
TS_NAME=$(tailscale status --json | python3 -c 'import json, sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')

mkdir -p "$CERT_DIR"
tailscale cert --min-validity=720h --cert-file="$CERT_DIR/tls.crt" --key-file="$CERT_DIR/tls.key" "$TS_NAME"
chmod 600 "$CERT_DIR/tls.key"

kubectl -n veriditi create secret tls veriditi-tls --cert="$CERT_DIR/tls.crt" --key="$CERT_DIR/tls.key" \
  --dry-run=client -o yaml | kubectl apply -f -
openssl x509 -in "$CERT_DIR/tls.crt" -noout -subject -enddate
