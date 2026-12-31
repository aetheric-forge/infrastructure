#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
    dev) machine=vulcan; uid=2a2df818-719f-496f-87c2-4c3da2fc5c5d; port=34939;;
    qa) machine=hermes; uid=52d6732c-64bc-49e1-ae06-6682fdc50ecd; port=34939;;
    prod) machine=hermes; uid=f159cafb-b368-41e6-91d4-d125bba1f372; port=34940;;
    *) exit 2;;
esac
deny() { printf 'Access denied — %s\n' "$1" >&2; exit 1; }
[[ "$(hostname -s | tr '[:upper:]' '[:lower:]')" = "$machine" ]] || deny "expected host $machine"
export KUBECONFIG="$HOME/.kube/config"
ctx="k3d-aetheric-$1"
login=$(id -un)
k() { kubectl --kubeconfig="$KUBECONFIG" --context="$ctx" --request-timeout=10s "$@"; }
if [[ "$machine" = hermes ]]; then
    case "$login/$1" in
        k8s-qa/qa|k8s-prod/prod)
            expected="k8s-$1"
            [[ $(kubectl config get-contexts -o name) = "$ctx" ]] || deny "$login requires only $ctx"
            ;;
        brian/qa)
            expected=system:admin
            # Read the operator's selection without overriding it. Never switch contexts.
            active=$(kubectl config current-context) || deny "select $ctx before continuing"
            [[ "$active" = "$ctx" ]] || deny "active context $active differs from requested $ctx"
            k config view --minify -o json | python3 -B "$(dirname "$0")/admin_context.py" "$ctx" "$uid"
            ;;
        *) deny "login $login is not approved for $1 on $machine";;
    esac
fi
[[ "$(k config view --minify -o jsonpath='{.clusters[0].cluster.server}')" = "https://0.0.0.0:$port" ]] || deny "unexpected API for $ctx"
tls=$(k config view --minify -o jsonpath='{.clusters[0].cluster.proxy-url}{.clusters[0].cluster.insecure-skip-tls-verify}{.clusters[0].cluster.tls-server-name}')
[[ -z "$tls" ]] || deny "unexpected proxy or TLS override for $ctx"
[[ "$(k get namespace kube-system -o jsonpath='{.metadata.uid}')" = "$uid" ]] || deny "kube-system UID mismatch for $ctx"
if [[ "$machine" = hermes ]]; then
    [[ "$(k auth whoami -o jsonpath='{.status.userInfo.username}')" = "$expected" ]] || deny "unexpected Kubernetes identity for $login on $ctx"
fi
printf 'Verified %s %s %s (login %s)\n' "$machine" "$ctx" "$uid" "$login"
