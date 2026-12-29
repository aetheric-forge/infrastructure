#!/usr/bin/env bash
# Called by the LDAP user on Hermes. Does not submit or approve anything.
set -euo pipefail
umask 077
envname=${1:?qa or prod}
case "$envname" in qa) port=34939;; prod) port=34940;; *) exit 2;; esac
user="k8s-$envname"
[[ $(hostname -s | tr '[:upper:]' '[:lower:]') = hermes && $(id -un) = "$user" ]]
cd "$HOME"
ctx="k3d-aetheric-$envname"
case "${2:-}" in
request)
    mkdir ".operator-$envname"
    cd ".operator-$envname"
    openssl req -nodes -new -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
        -keyout operator.key -out operator.csr -subj "/CN=$user"
    cat > request.yaml <<EOF
apiVersion: certificates.k8s.io/v1
kind: CertificateSigningRequest
metadata:
  name: $user-$(date +%s)
spec:
  request: $(openssl base64 -A -in operator.csr)
  signerName: kubernetes.io/kube-apiserver-client
  expirationSeconds: 86400
  usages: ["digital signature", "client auth"]
EOF
    ;;
configure)
    cd ".operator-$envname"
    [[ ! -e config && ! -L config ]]
    openssl x509 -in operator.crt -checkend 300 -noout
    [[ $(openssl x509 -in operator.crt -noout -subject -nameopt RFC2253) = "subject=CN=$user" ]]
    openssl x509 -in operator.crt -pubkey -noout > certificate.pub
    openssl pkey -in operator.key -pubout > operator.pub
    cmp certificate.pub operator.pub
    export KUBECONFIG="$PWD/config"
    kubectl config set-cluster "$ctx" --server="https://0.0.0.0:$port" --certificate-authority="$PWD/api-ca.pem"
    kubectl config set-credentials "$user" --client-key="$PWD/operator.key" --client-certificate="$PWD/operator.crt"
    kubectl config set-context "$ctx" --user="$user" --cluster="$ctx"
    kubectl config use-context "$ctx"
    ;;
*) exit 2;;
esac
