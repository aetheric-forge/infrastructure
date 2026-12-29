#!/usr/bin/env bash
# One approved stage per call. Run locally on the intended host only.
set -euo pipefail
umask 077
envname=${1:?environment}
dir=${2:?approved render directory}
stage=${3:?stage}
base=$(cd "$(dirname "$0")" && pwd)
export KUBECONFIG="$HOME/.kube/config"
ctx="k3d-aetheric-$envname"
k() { kubectl --context="$ctx" "$@"; }
verify() {
    bash "$base/check-access.sh" "$envname"
    python3 - "$dir/identity.json" "$envname" <<'PY'
import json,sys
if json.load(open(sys.argv[1]))["environment"] != sys.argv[2]:
    sys.exit("mismatched render")
PY
}
apply() {
    verify
    k apply --server-side --field-manager=forge-local-v2 -f "$dir/$1.yaml"
}
verify
if [[ "${FORGE_RUN_TARGET:-}" != "$envname/$stage" ]]; then
    read -r -p "Enter $envname/$stage to continue: " answer
    [[ "$answer" = "$envname/$stage" ]]
fi
case "$stage" in
manager)
    apply namespaces
    apply manager
    for deployment in cert-manager cert-manager-webhook cert-manager-cainjector; do
        k -n cert-manager rollout status deployment/"$deployment" --timeout=180s
    done
    ;;
step)
    k -n step-ca get secret step-ca-signer -o name
    k -n step-ca get configmap step-ca-chain -o name
    [[ $(k -n step-ca get pvc step-ca-data -o jsonpath='{.status.phase}') = Bound ]]
    sc=$(k -n step-ca get pvc step-ca-data -o jsonpath='{.spec.storageClassName}')
    [[ -n "$sc" && "$sc" != local-path ]]
    [[ $(k get storageclass "$sc" -o jsonpath='{.provisioner}') = kubernetes.io/no-provisioner ]]
    apply step
    k -n step-ca rollout status deployment/step-ca --timeout=180s
    ;;
trust)
    root=${4:?approved public root PEM}
    [[ $(grep -c 'BEGIN CERTIFICATE' "$root") = 1 ]]
    ! grep -q 'PRIVATE KEY' "$root" || exit 1
    openssl verify -CAfile "$root" "$root"
    hash=$(openssl x509 -in "$root" -outform DER | openssl dgst -sha256 | awk '{print $NF}')
    [[ "$hash" = "${5:?approved lowercase SHA256 without separators}" ]]
    while read -r ns; do
        k -n "$ns" create secret generic forge-local-v2-trust --from-file=ca.crt="$root" \
            --dry-run=client -o yaml | k apply --server-side --field-manager=forge-local-v2 -f -
    done < "$dir/trust-namespaces"
    ;;
issuer)
    k -n step-ca rollout status deployment/step-ca --timeout=60s
    k -n cert-manager get secret "cert-manager-$envname-tsig" -o name
    python3 -B "$base/private_acme.py" "$dir/issuer.template.json" "${4:?exported root}" "${5:?verified fingerprint}" |
        k apply --server-side --field-manager=forge-local-v2 -f -
    k wait --for=condition=Ready clusterissuer/forge-local-v2 --timeout=120s
    apply certificates
    k wait --for=condition=Ready -f "$dir/certificates.yaml" --timeout=240s
    ;;
routes)
    k get ingressclass traefik
    k wait --for=condition=Ready -f "$dir/certificates.yaml" --timeout=30s
    apply routes
    ;;
dns-preview)
    replicas=$(k -n external-dns get deployment dns-private-external-dns --ignore-not-found -o jsonpath='{.spec.replicas}')
    [[ -z "$replicas" || "$replicas" = 0 ]] || { echo "Active DNS writer left running" >&2; exit 1; }
    apply dns-preview
    k wait --for=condition=Established crd/dnsendpoints.externaldns.k8s.io --timeout=60s
    apply records
    ;;
dns-enable)
    k -n external-dns get secret "external-dns-$envname-tsig" -o name
    k diff -f "$dir/records.yaml"
    apply dns-enabled
    k -n external-dns rollout status deployment/dns-private-external-dns --timeout=180s
    ;;
*) exit 2;;
esac
