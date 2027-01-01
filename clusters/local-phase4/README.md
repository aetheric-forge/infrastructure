# Phase 4 | Local k3d runbook

This additive path runs from the infrastructure checkout. It replaces the replay's ingress-nginx, MetalLB, legacy CA bootstrap and both legacy DNS paths for local use. Do not apply those replay groups, generated legacy Ingress objects, old issuer bundles, or Web redirect alongside it. Use the application workload definitions separately. It does not provision databases, storage, VMs, cluster networking or application identities.

## Offline review

Run from clusters/local-phase4 with Bash, Python 3.10+, PyYAML, jsonschema, pexpect, Helm 3, OpenSSL 3, age, tar and nginx. Use a fresh private output directory outside Git. Supply the previously pinned cert-manager-v1.18.2.tgz and external-dns-1.24.0.tgz chart cache. The renderer checks both SHA-256 digests.

```bash
set -euo pipefail
umask 077
: "${CACHE:?absolute chart directory}" "${REVIEW:?absolute private output directory}"
mkdir -p "$REVIEW"
python3 -B verify.py "$CACHE" "$(command -v nginx)"
python3 -B verify_custody.py
python3 -B -m unittest test_watch
for env in dev qa prod; do
  python3 -B render.py "$env" "$CACHE" "$REVIEW/$env-preview"
done
```

Preview has a stopped private controller and no enabled file. The following is the settings **shape**, with invalid provider and key names. The DEV backend is the observed Docker bridge NodePort, conditional on host reachability. The two loopback ports are proposed VM forwards only. Neither loopback nor Docker addresses appear as DNS record targets.

```json
{
  "address":"unconfirmed.invalid",
  "port":5335,
  "keys":{"dev":"unconfirmed-dev.invalid","qa":"unconfirmed-qa.invalid","prod":"unconfirmed-prod.invalid"},
  "backends":{"dev":"172.21.0.2:32211","qa":"127.0.0.1:30443","prod":"127.0.0.1:31443"}
}
```

## Single administrator review

* Confirm the RFC2136 LAN IPv4 and port, separate HMAC-SHA256 identities, per-cluster Secret delivery and signed zone-read authorization. Compare each grants.review with the DNS administrator's existing int.aethericforge.ca policy. It is a fragment for review, never replace the entire zone policy. Require default denial outside those exact A and registry TXT names, including no ACME or wildcard grants. A signed zone read can expose other environments. Do not inspect the DNS host. Existing internal resolution stays in place.
* Approve Vulcan forwarding and the proposed Hermes NGINX frontend on 192.168.1.40. Confirm separate persistent VM loopback forwards to QA 172.18.0.3:30898 and PROD 172.19.0.3:30255. Verify each again at rollout. Require Hermes mount persistence and fail-closed startup before either rollout. Preserve all incumbent Vulcan virtual hosts and their default server selection. No public frontend or production transfer is authorized.
* Name separate offline root and intermediate custodians, encrypted backup destinations in independent failure domains, recovery passphrase escrow and the client trust distribution owner. Confirm the cluster can protect the runtime intermediate, limit Secret access, enforce certificate request policy and monitor expiry. Approve the scoped installer role separately from observer access.
* Confirm reviewed workload inputs and image availability, including the origin sidecar image. Approve TLS client trust changes only in the new workloads. No changes to LDAP membership, operating system trust, existing Campus or World Forge settings or workload UIDs/GIDs 11001, 11002, 11003.

## Hermes QA administrator access

The approved local login `brian` may use the QA profile with multiple contexts in a private ~/.kube/config. Select `k3d-aetheric-qa` yourself before running the workflow. Verify the selection with `kubectl --kubeconfig "$HOME/.kube/config" config current-context`. The workflow checks your selection and pins individual requests to the requested environment. It never changes the active context.

The QA administrator must use the QA cluster entry and admin@k3d-aetheric-qa certificate credentials with the embedded API CA. The guard checks the QA profile and startup approval, HTTPS endpoint, TLS settings, kube-system UID and authenticated system:admin identity. The profile operator stays k8s-qa. The plan displays the actual login separately. This exception applies only to Brian on Hermes for QA. It grants no Kubernetes privileges and does not enable PROD through this workflow. Existing dedicated Hermes operators still require their single environment context and matching Kubernetes identity.

## Operator login

Keep current kubeconfigs. Use SSH login on Vulcan for DEV. On Hermes the existing LDAP users k8s-qa and k8s-prod must have passwords and private homes. Each runs `bash operator.sh qa request` or its prod equivalent once in a fresh home. Only request.yaml goes to the corresponding local bootstrap administrator. Independently verify the request's digest, CN, lack of organizations, public key, signer and target cluster before submitting it with the matching explicit context. Approve only the reviewed CSR by its exact name. Return its decoded status.certificate as operator.crt and the authenticated public API CA as api-ca.pem to the user's .operator-ENV directory. This is the Kubernetes API CA, distinct from application PKI. The administrator applies the matching operator.yaml once. The operator runs `bash operator.sh qa configure` with their environment, then installs the new private config only if none exists.

```bash
mkdir -p -m 700 "$HOME/.kube"
test ! -e "$HOME/.kube/config" && test ! -L "$HOME/.kube/config" && ln "$HOME/.operator-$env/config" "$HOME/.kube/config"
bash check-access.sh "$env"
```

The one-day requested client certificate is read-only through the supplied binding. Plan renewal before expiry using a new private request directory and reviewed replacement. Verify opposite-cluster denial and review existing alternate write paths. Password authentication protects fresh login only. Do not distribute admin kubeconfigs. Installer stages require separately authorized time-limited privileges on the verified identity. No script grants cluster-admin or deletes Athena files.

## Deployment sequence after approval

Run DEV, then QA. Keep PROD as a review artifact until an independent production gate. Set env to exactly one environment per login. Configure the approved settings file with names only, never secret values. Treat generated manifests as trusted reviewed inputs and do not apply the directory recursively.

```bash
env=dev
out="$REVIEW/$env-approved"
python3 -B render.py "$env" "$CACHE" "$out" --approved-settings "$REVIEW/approved.json"
bash check-access.sh "$env"
bash deploy.sh "$env" "$out" manager
```

1. Use the existing offline custody process for a new root and intermediate per environment. Skip the following fallback if you already have the new hierarchy. The fallback runs once per environment on an offline encrypted workstation. Use four new absolute backup directories, two independent age recipients and distinct escrowed key passphrases. Decrypt and test both copies of each archive separately in isolated encrypted workspaces. Verify the public keys match the certificates and verify the intermediate chain. Record root fingerprints independently. Seal the root workspace offline. Never transfer the root key, root archives or root passphrase to cluster hosts. No legacy recovery or renewal dependency.

```bash
bash custody.sh "$env" "$ROOT_A" "$ROOT_B" "$SIGNER_A" "$SIGNER_B" "$ROOT_RECIPIENT" "$SIGNER_RECIPIENT"
```

2. Step CA owns the encrypted intermediate. Only Step CA signs application and edge leaves through its DNS-01 ACME provisioner. Do not import a CA private key into cert-manager. Retire any earlier instructions about a manual host CSR. Never place the root key in Kubernetes.

Follow [Hermes QA preparation](hermes-step.md) and the Phase 2 storage process to enroll a dedicated, backed-up step-ca/step-ca-data PVC for the ACME database at /home/step/db. Confirm it is bound to the approved storage, writable by the environment LDAP UID on Hermes or UID 1000 on DEV and empty or explicitly recovered for this version. No implicit local-path or retained volume fallback. The universe workflow creates the first two objects from reviewed custody exports. Deliver the third separately.

* step-ca/step-ca-chain ConfigMap with root_ca.crt and intermediate_ca.crt in PEM format.
* step-ca/step-ca-signer Secret with intermediate_ca_key (encrypted) and password. Protect namespace access, restrict pod creation and exec, and back up the ACME database independently of the signing hierarchy.
* cert-manager/cert-manager-ENV-tsig Secret with tsig-secret for private DNS-01, using the configured challenge key. ExternalDNS uses a different identity. Challenge writers require only the exact challenge TXT names including cleanup of their own validation values. Never grant general service record deletion.

Run make configure again to migrate a pre-ACME profile. The old three-environment settings path uses default challenge key names. Review issuer.template.json before any issuance. It is incomplete until deploy.sh pins the verified CA bundle. Make sure the dedicated private validation view covers every identifier in the template. This includes split-view Web and SSO names and RabbitMQ service and wildcard names. The original int.aethericforge.ca grant alone cannot validate these. Confirm Step CA and cert-manager can resolve the challenge TXT values through private DNS. Kubernetes service zones may need a dedicated challenge view. Do not authorize public writes or redirect the entire cluster DNS zone. Stage the signer only once the custody and storage conditions hold.

```bash
# From repository root, after the preparation below
make create universe STAGE=storage-step-ca
make create universe STAGE=step-material
make create universe STAGE=step
cd clusters/local-phase4
bash export-root.sh "$env" "$REVIEW/root_ca.crt"
```

Compare the displayed SHA-256 with the custodian's recorded fingerprint. The operator handles workstation trust separately. Use only the public certificate and independently verified lowercase fingerprint without colons for the Kubernetes stages. No workstation or LDAP trust store is modified.

```bash
ROOT_PEM="$REVIEW/root_ca.crt"
bash deploy.sh "$env" "$out" trust "$ROOT_PEM" "$ROOT_SHA256"
bash deploy.sh "$env" "$out" issuer "$ROOT_PEM" "$ROOT_SHA256"
```

The private ClusterIssuer uses https://step-ca.step-ca.svc.cluster.local/acme/acme/directory with caBundle and an environment-specific ACME account Secret. cert-manager renews pod certificates. Keep the root fingerprint and issuer expiration under review and reissue leaves as needed on rotation.

3. The trust stage distributes only the new public root as forge-local-v2-trust, key ca.crt, in the listed namespaces. Traefik transports consume it directly. Mount it in new OIDC, Admin, Web, console, database backup and S3 clients and add it to their application-specific existing CA sets. Use Keycloak truststore paths, OAuth proxy provider CA files, Velero BSL caCert and the CNPG endpointCA reference. Preserve unrelated roots and LDAP trust. Configure RabbitMQ caSecretName to the new Secret and check the operator's expected CA key. Keep its TLS Secret rabbitmq-server-tls. Validate the actual pod DNS SANs. Use the per-environment SSO hostname, HTTPS scheme and int.aethericforge.ca realm for console and application callbacks. Never enable a second generated ingress.

4. Deploy reviewed workload inputs with Keycloak forge-keycloak-tls, Argo CD argocd-server-tls and SeaweedFS seaweedfs-s3-tls mounted at the existing TLS path on port 8334. Preserve the original S3 Host and signed paths. No HTTP fallback. For HTTP-only workloads prepare the following before workload installation. Each input is one clean desired resource, with an explicit namespace. RabbitMQ uses its operator CR and the approved generated service selector. Inspect the resulting override and ensure the operator preserves its own container. Keep the original workload IDs and storage configuration. Do not apply raw live exports.

```bash
for app in www admin console rabbitmq; do
  python3 -B origins.py "$app" "$INPUT/$app-workload.yaml" "$INPUT/$app-service.yaml" "$out/$app-origin.yaml"
done
```

The outputs contain a ConfigMap, a ClusterIP Service on 9443 and the transformed workload. Install through the approved application rollout, preserving existing policies and restricting direct HTTP access. The NGINX process in each HTTP-only pod terminates verified origin TLS and forwards to loopback only. The cluster controller remains Traefik. Check that read-only root filesystem, image, mounted Secret permissions and 9443 probes work. Verify service endpoints and SANs before installing routes.

```bash
bash deploy.sh "$env" "$out" routes
```

5. Vulcan requires a terminating frontend to coexist with incumbent NGINX. The private Certbot profile handles its own edge key and chain. Prefer the isolated SNI passthrough frontend for Hermes once approved. It does not need host certificates. The following commands are for DEV only. Use a trusted root-owned copy of reviewed scripts and profiles before running privileged commands.

Install the verified public root at /etc/forge/dev/root.pem and its lowercase fingerprint without separators at /etc/forge/dev/root.sha256 for Certbot and NGINX only. The private DNS file /etc/forge/dev/private-dns.ini must be mode 0600. Supply dns_rfc2136_server, dns_rfc2136_port, dns_rfc2136_name, dns_rfc2136_secret and dns_rfc2136_algorithm through the credential process. Grant only the challenge names for the edge. Do not put the secret in the profile. In the verified local operator session, start the loopback-only tunnel and leave it running during the request.

```bash
bash check-access.sh dev
kubectl --context=k3d-aetheric-dev -n step-ca port-forward --address 127.0.0.1 service/step-ca 19443:443
```

In the separate authorized frontend session, set ACME_EMAIL to the configured contact. Run one operation at a time. Stop the tunnel after use. Schedule renewal only with an authenticated tunnel and a reviewed deploy hook that tests NGINX before reload.

```bash
bash certbot-profile.sh "$out" private issue
bash certbot-profile.sh "$out" private renew
```

The public Certbot profile defaults to Let's Encrypt production with the Cloudflare plugin and a separate public-dns.ini credential file. It requires explicit APPROVED_PUBLIC_ACME matching the environment plus explicit public hostnames for issuance. Public ACME, renewal and public DNS changes remain off in this deployment. Do not test against a public directory without authorization. Installed incumbent Certbot timers do not cover the new isolated directories.

Verify host forwarding, NGINX configuration with nginx -t, incumbent routing, SNI and Host isolation and large OAuth session headers. Test S3 hostname and chain validation and confirm wrong names fail. Confirm Web and SSO through curl --resolve before DNS changes.

6. Administrator applies the following A additions only after successful forwarding. DEV dev-www.aethericforge.ca and dev-sso.aethericforge.ca use 192.168.1.240. QA qa.aethericforge.ca, qa-www.aethericforge.ca and qa-sso.aethericforge.ca use 192.168.1.40. Preserve the existing apex, www, sso and admin.int overrides until cutover. Keep incumbent admin.int excluded from the writer until an explicit ownership transfer. No other manual platform duplicates. No public DNS changes.

7. Supply external-dns/external-dns-ENV-tsig with key tsig-secret through the approved credential process. The first stage installs a stopped controller and namespaced DNSEndpoint objects. Review all objects in external-dns against the grants. Restrict edits there to authorized operators. The [v0.24 TXT registry](https://github.com/kubernetes-sigs/external-dns/blob/v0.24.0/docs/registry/txt.md) uses the explicit record type prefix. Verify signed reads, exact generated TXT names and proposed changes before starting the single private replica. Do not run preview on an already active writer.

```bash
bash deploy.sh "$env" "$out" dns-preview
bash deploy.sh "$env" "$out" dns-enable
```

After policy approval routine creations within scope require no separate approval. Check Pi-hole and pod answers against the intended LAN target. Create-only cannot move existing records. Keep automatic deletion off. On drift, stop the writer, preserve data and current records, revert only the new forwarding include and restore previous routes under review. Never run deletion or public updates as rollback.

## Temporary local alerts

Run one foreground process in each authenticated session. Use the local host and user specified below. No service or schedule is installed. To make monitoring persistent, supervise each command in the corresponding user's approved session and test the notification channel. No central notification destination is assumed.

```bash
python3 -B watch.py dev --loop   # Vulcan
python3 -B watch.py qa --loop    # Hermes, k8s-qa
python3 -B watch.py prod --loop  # Hermes, k8s-prod
```

Every five minutes the watcher verifies the local context and UID and compares LAN IPv4, Traefik LoadBalancer addresses and HTTPS NodePort with the December baseline. It alerts on changes, failed checks and recovery via stderr, system logger and desktop notification when available. One-shot mode exits nonzero on drift. No auto-acceptance. QA and PROD share a LAN address but have distinct service baselines. DEV host changes also affect incumbent production overrides. Review them manually. Never copy a bridge address into Pi-hole.

Optional WAN monitoring requires an authorized local IPv4/IPv6 source updated at least every 15 minutes. No external lookup is built in. Use --wan-file PATH --baseline JSONFILE where JSONFILE maps the environment name to an object with lan and lb arrays, https integer and wan string. Supply only the approved public IP. No DNS management is performed. Replace the baseline only after manual validation.

## Collect local deployment inputs

Run `make configure` and select local. The default path creates a mode 0600 per-environment profile under ~/.config/forge-local-v2 in a private directory. Set FORGE_CONFIG_DIR to choose another private directory outside the checkout. Select legacy explicitly for the original cloud and Compose configuration. The local path performs no egress lookup, never reads or writes .env and never requests root private keys or Cloudflare credentials.

After [Phase 1 enrollment](../../docs/environment-profiles.md), local configuration offers an optional step to collect missing credentials. To keep an existing profile unchanged, run these commands in an interactive terminal on the target host.

    make configure ENVIRONMENT=qa CREDENTIALS_ONLY=yes
    make profile-check ENVIRONMENT=qa CONTEXT=k3d-aetheric-qa

Check the displayed environment, context, LDAP URI and TSIG names. Enter each base64 secret from its corresponding DNS key at the hidden prompt, then the LDAP bind DN and password. Confirm the password. Blank skips a key or the DN. No input is accepted from pipes. The two TSIG files each hold one base64 value. The ldap_bind file contains a JSON object with dn and password fields. Files are plaintext, mode 0600, in owner-only directories at the private Phase 1 secret_files paths. Keep them outside Git. Existing files are preserved. Use the approved credential rotation process to replace them.

No credentials are included in profile JSON or renders. Collection alone does not create Kubernetes Secrets, update DNS, test LDAP authentication or approve credential delivery.

Use pending for outstanding custody, recovery, forwarding, issuer import or DNS approvals. Approval references are administrator attestations, not live verification. Confirm the operator, pinned LAN target, local context and identity. Only the new intermediate is required in the issuer Secret. The cert-manager TSIG name identifies the private ACME DNS-01 solver. To change the fixed environment-to-host mapping, review the code before deployment. The legacy three-environment approved settings shape is retained for compatibility.

    make configure CONFIGURE_MODE=local ENVIRONMENT=dev
    python3 -B clusters/local-phase4/render.py dev "$CACHE" "$REVIEW/dev-new" --profile "$HOME/.config/forge-local-v2/dev.json"

Alternatively set PLATFORM_CACHE and PHASE4_OUTPUT on the make command to render into a fresh directory in one step. No deployment is performed. A preview omits dns-enabled.yaml. The private writer enable choice defaults to no on every run. Compare key names across hosts before activation. Sibling profile checks cover only profiles stored together. Use the profile's root and sha256 fields for both trust and issuer stages. Keep issuer and DNS Secret delivery in the approved custody and credential systems.

## Plan and deploy from a saved profile

From the repository root, optionally merge the three directory settings from .env.example into .env. Environment variables take precedence. The local commands never evaluate .env as shell code.

    make configure
    make plan universe
    make create universe

Choose a saved profile by name on the correct host. The plan uses a temporary render and live reads. SKIP means the rendered fields match and applicable readiness checks passed. APPLY identifies the next reconciliation. BLOCK lists missing prerequisites. WAIT means the stage depends on that earlier result. The plan does not invoke deployment helpers or write cluster resources.

Create requests one explicit confirmation such as dev/deploy after profile selection. It checks host, context and namespace UID, then works through manager, storage-step-ca, step-material, step, trust, issuer, routes, dns-preview and dns-enable in order. Each change is checked again before proceeding. A first error or unmet prerequisite stops the run. Resolve it and rerun the same command. No progress file is required. An active private writer is never intentionally scaled down by preview. Publication still requires an enabled profile and reviewed credentials. A disabled profile stops at the publication gate.

    make create universe STAGE=render
    make create universe STAGE=issuer

Use STAGE=render for an offline persistent preview. Other individual stages check their prerequisites and stop if an earlier stage is incomplete. Use universe for all three Step stages. Direct deploy.sh Step execution is disabled. New profiles do not select public publication or production traffic changes.

This workflow orchestrates the local Phase 4 resources in this checkout. It requires existing clusters and approved storage, signing material and application releases. It checks Service ports and ready EndpointSlices before enabling Traefik routes. Physical custody, host forwarding, credential delivery, workstation trust and manual Pi-hole records remain outside the cluster deployment. Never run the legacy create.sh path for these local environments.

### Hermes QA private DNS

For the QA cluster only, verify the kube-system UID against the QA profile and confirm CoreDNS imports `/etc/coredns/custom/*.server`. Run from clusters/local-phase4 with the QA administrator context.

```bash
kubectl --context k3d-aetheric-qa apply --server-side --field-manager=forge-qa-internal-dns -f coredns-qa.yaml
kubectl --context k3d-aetheric-qa -n step-ca exec deploy/step-ca -- nslookup -type=SOA int.aethericforge.ca.
kubectl --context k3d-aetheric-qa -n step-ca exec deploy/step-ca -- nslookup -type=A kubernetes.default.svc.cluster.local.
```

Allow time for the projected ConfigMap and CoreDNS reload. The private zone goes to Erwin on port 5335. The public-domain aliases and Kubernetes service names are outside this forwarder. To roll back only this entry, preserve any other custom DNS keys and remove the QA key.

```bash
kubectl --context k3d-aetheric-qa -n kube-system patch configmap coredns-custom --type=merge -p '{"data":{"forge-qa-internal.server":null}}'
```

### Hermes QA workload issuance

The QA issuer uses the private Step CA ACME directory for twelve of the thirteen workload certificates. Its RFC2136 solver handles the five internal application names on Erwin. Its Cloudflare DNS-01 solver handles only qa.aethericforge.ca, qa-www.aethericforge.ca and qa-sso.aethericforge.ca. These workload certificates are independent of the Let's Encrypt edge lineage on Hermes.

Deliver the Cloudflare API token as key `api-token` in `cert-manager/cloudflare-qa-dns01` through the credential process. Keep values out of renders and Git. If rotating a shared token, update both the Secret and the separate Hermes Certbot credential. Check challenge creation and cleanup on both providers before recording the QA challenge policy reference.

The thirteenth certificate, `rabbitmq-server-tls`, uses a [namespaced StepIssuer](qa-step-issuer.md) for Kubernetes service names. The QA profile includes it in `certificates.yaml` when the dedicated provisioner file is present. Otherwise it stays in `rabbitmq-pending.yaml`. Apply only named stages.
