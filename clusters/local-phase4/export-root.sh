#!/usr/bin/env bash
# Export a single public certificate. Never install it in the OS trust store.
set -euo pipefail
umask 077
envname=${1:?environment}
out=${2:?new output file}
base=$(cd "$(dirname "$0")" && pwd)
export KUBECONFIG="$HOME/.kube/config"
bash "$base/check-access.sh" "$envname"
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
kubectl --context="k3d-aetheric-$envname" -n step-ca exec deployment/step-ca -c step-ca -- \
    cat /home/step/certs/root_ca.crt | openssl x509 -outform PEM > "$tmp"
openssl verify -CAfile "$tmp" "$tmp"
openssl x509 -in "$tmp" -noout -subject -fingerprint -sha256
set -C
cat "$tmp" > "$out"
