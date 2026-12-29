#!/usr/bin/env bash
# Caller runs with the appropriate host privileges and an active private tunnel if needed.
set -euo pipefail
dir=${1:?render directory}
profile=${2:?private or public}
action=${3:?issue or renew}
envname=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["environment"])' "$dir/identity.json")
case "$envname" in dev|qa|prod) ;; *) exit 2;; esac
base="/etc/forge/$envname"
case "$profile" in
private)
    export REQUESTS_CA_BUNDLE="$base/root.pem"
    fingerprint=$(openssl x509 -in "$REQUESTS_CA_BUNDLE" -outform DER | openssl dgst -sha256 | awk '{print $NF}')
    [[ "$fingerprint" = "$(cat "$base/root.sha256")" ]]
    cmp "$base/root.pem" <(openssl x509 -in "$base/root.pem" -outform PEM)
    port=$(python3 -c 'import sys; print(dict(dev=19443,qa=19444,prod=19445)[sys.argv[1]])' "$envname")
    curl --noproxy '*' --cacert "$base/root.pem" --fail --silent --show-error --max-time 10 \
        "https://127.0.0.1:$port/acme/acme/directory" >/dev/null
    export NO_PROXY=127.0.0.1
    ;;
public)
    [[ "${APPROVED_PUBLIC_ACME:-}" = "$envname" ]] || { echo "Public ACME disabled"; exit 2; }
    unset REQUESTS_CA_BUNDLE CURL_CA_BUNDLE
    ;;
*) exit 2;;
esac
args=(--config "$dir/certbot-$profile.ini" --non-interactive --no-directory-hooks)
case "$action" in
issue)
    if [[ "$profile" = private ]]; then
        while read -r name; do args+=(-d "$name"); done < "$dir/edge-names"
        args+=(--cert-name "edge-$envname")
    else
        [[ -n "${4:-}" ]] || exit 2
        shift 3
        for name in "$@"; do
            [[ "$name" =~ ^([a-z0-9-]+\.)?aethericforge\.ca$ ]] || exit 2
            args+=(-d "$name")
        done
    fi
    exec certbot certonly "${args[@]}" --agree-tos --email "${ACME_EMAIL:?provide ACME contact}"
    ;;
renew) exec certbot renew "${args[@]}" ;;
*) exit 2;;
esac
