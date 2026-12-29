#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
    dev) machine=vulcan; uid=2a2df818-719f-496f-87c2-4c3da2fc5c5d; port=34939;;
    qa) machine=hermes; uid=52d6732c-64bc-49e1-ae06-6682fdc50ecd; port=34939;;
    prod) machine=hermes; uid=f159cafb-b368-41e6-91d4-d125bba1f372; port=34940;;
    *) exit 2;;
esac
[[ "$(hostname -s | tr '[:upper:]' '[:lower:]')" = "$machine" ]]
export KUBECONFIG="$HOME/.kube/config"
ctx="k3d-aetheric-$1"
k() { kubectl --context="$ctx" --request-timeout=10s "$@"; }
if [[ "$machine" = hermes ]]; then
    [[ $(id -un) = "k8s-$1" && $(kubectl config get-contexts -o name) = "$ctx" ]]
fi
[[ "$(k config view --minify -o jsonpath='{.clusters[0].cluster.server}')" = "https://0.0.0.0:$port" ]]
[[ -z "$(k config view --minify -o jsonpath='{.clusters[0].cluster.proxy-url}{.clusters[0].cluster.insecure-skip-tls-verify}')" ]]
[[ "$(k get namespace kube-system -o jsonpath='{.metadata.uid}')" = "$uid" ]]
if [[ "$machine" = hermes ]]; then
    [[ "$(k auth whoami -o jsonpath='{.status.userInfo.username}')" = "k8s-$1" ]]
fi
printf 'Verified %s %s %s\n' "$machine" "$ctx" "$uid"
