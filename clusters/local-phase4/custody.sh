#!/usr/bin/env bash
# Run on an offline custody workstation, never inside a cluster.
set -euo pipefail
umask 077
envname=${1:?dev qa prod}
case "$envname" in dev|qa|prod) ;; *) exit 2;; esac
a=${2:?root backup directory}
b=${3:?independent root backup directory}
c=${4:?signer backup directory}
d=${5:?independent signer backup directory}
root_recipient=${6:?root age recipient}
issuer_recipient=${7:?signer age recipient}
[[ "$root_recipient" != "$issuer_recipient" ]]
for dir in "$a" "$b" "$c" "$d"; do
    [[ "$dir" = /* ]]
    [[ -d "$dir" && ! -e "$dir/$envname-v2.age" ]]
done
[[ $(realpath "$a" "$b" "$c" "$d" | sort -u | wc -l) -eq 4 ]]
mkdir "$envname-v2"
cd "$envname-v2"
mkdir root signer
# OpenSSL prompts for separate passphrases. Nothing confidential goes in argv.
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-384 -aes-256-cbc -out root/root.key
openssl req -new -x509 -sha384 -days 3650 -key root/root.key -out root/root.pem \
    -subj "/CN=Forge $envname Offline Root v2" -addext 'basicConstraints=critical,CA:TRUE,pathlen:1' \
    -addext 'keyUsage=critical,keyCertSign,cRLSign'
openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-384 -aes-256-cbc -out signer/issuer.key
openssl req -new -key signer/issuer.key -out issuer.csr -subj "/CN=Forge $envname Issuer v2"
cat > issuer.ext <<'EXT'
basicConstraints=critical,CA:TRUE,pathlen:0
keyUsage=critical,keyCertSign,cRLSign
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid:always
EXT
openssl x509 -req -in issuer.csr -CA root/root.pem -CAkey root/root.key \
    -days 1095 -sha384 -extfile issuer.ext -out signer/issuer.pem
openssl verify -CAfile root/root.pem signer/issuer.pem
cp root/root.pem signer/
for kind in root signer; do
    recipient=$root_recipient
    [[ "$kind" = root ]] || recipient=$issuer_recipient
    tar -cf - "$kind" | age -r "$recipient" -o "$kind.age"
done
for slot in "$a" "$b"; do cp -n root.age "$slot/$envname-v2.age"; cmp root.age "$slot/$envname-v2.age"; done
for slot in "$c" "$d"; do cp -n signer.age "$slot/$envname-v2.age"; cmp signer.age "$slot/$envname-v2.age"; done
openssl x509 -noout -fingerprint -sha256 -in root/root.pem
