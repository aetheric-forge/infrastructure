#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/paths.sh"

unset CLOUD
source "$ROOT_DIR/.env"
source "$ROOT_DIR/scripts/lib/cloud-only.sh"
source "$ROOT_DIR/.env.pulumi.generated"

FORGE_DB_NAMESPACE="forge-db"
KEYCLOAK_NAMESPACE="keycloak-system"
MINIO_NAMESPACE="minio"
VELERO_NAMESPACE="velero"
ARGOCD_NAMESPACE="argocd"
STEP_CA_NAMESPACE="step-ca"
RABBITMQ_NAMESPACE="rabbitmq"
FORGE_MONGO_NAMESPACE="forge-mongo"
REDIS_NAMESPACE="redis"
SEAWEEDFS_NAMESPACE="seaweedfs"
MONITORING_NAMESPACE="monitoring"

function require_env() {
	for name in "$@"; do
		: "${!name:?$name must be set}"
	done
}

function ensure_namespace() {
	local namespace=$1

	kubectl create namespace "$namespace" --dry-run=client -o yaml | kubectl apply -f -
}

function apply_literal_secret() {
	local namespace=$1
	local secret_name=$2
	shift 2

	echo "[Forge] applying live secret ${namespace}/${secret_name}..."
	ensure_namespace "$namespace"

	kubectl -n "$namespace" create secret generic "$secret_name" \
		"$@" \
		--dry-run=client -o yaml |
		kubectl apply -f -
}

function secret_exists() {
	local namespace=$1
	local secret_name=$2

	kubectl -n "$namespace" get secret "$secret_name" >/dev/null 2>&1
}

function encrypt_file() {
	local out_file=$1
	local content=$2

	mkdir -p "$(dirname "$out_file")"
	printf '%s\n' "$content" >"$out_file"
	sops --encrypt --in-place "$out_file"
}

function create_sops_secret() {
	local namespace=$1
	local secret_name=$2
	local out_file=$3
	local content=$4

	if secret_exists "$namespace" "$secret_name" && [[ -f "$out_file" ]]; then
		echo "[Forge] ${namespace}/${secret_name} already exists; skipping"
		return
	fi

	echo "[Forge] creating SOPS secret ${namespace}/${secret_name}..."
	ensure_namespace "$namespace"
	if [[ -f "$out_file" ]]; then
		# we assume that the current secret is populated with the contents of the existing file. delete if not true.
		return
	fi
	encrypt_file "$out_file" "$content"
}

function rand_alnum() {
	local length=$1

	openssl rand -hex "$length" | tr -d '\n' | cut -c 1-"$length"
}

function indent_file() {
	local file=$1

	sed 's/^/    /' "$file"
}

function opaque_secret() {
	local namespace=$1
	local name=$2
	local string_data=$3

	cat <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: $name
  namespace: $namespace
type: Opaque
stringData:
$string_data
EOF
}

function basic_auth_secret() {
	local namespace=$1
	local name=$2
	local username=$3
	local password=$4

	cat <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: $name
  namespace: $namespace
type: kubernetes.io/basic-auth
stringData:
  username: $username
  password: $password
EOF
}

function wait_for_cluster() {
	echo "[Forge] Waiting for cluster..."

	for _ in $(seq 1 60); do
		if kubectl get nodes >/dev/null 2>&1; then
			return
		fi

		sleep 5
	done

	echo "[Forge] cluster did not become reachable in time"
	return 1
}

function bootstrap_argocd_access() {
	ensure_namespace "$ARGOCD_NAMESPACE"

	apply_literal_secret "$ARGOCD_NAMESPACE" "sops-age" \
		--from-file=keys.txt="$SOPS_AGE_KEY"

	apply_literal_secret "$ARGOCD_NAMESPACE" "repo-git-ssh" \
		--from-file=sshPrivateKey="$SSH_REPO_KEY"

	kubectl patch secret repo-git-ssh -n "$ARGOCD_NAMESPACE" --type merge -p "
{
  \"metadata\": {
    \"labels\": {
      \"argocd.argoproj.io/secret-type\": \"repository\"
    }
  },
  \"stringData\": {
    \"type\": \"git\",
    \"url\": \"${GIT_REPO_URL}\"
  }
}
"
}

function bootstrap_dns_secrets() {
	apply_literal_secret "external-dns" "cloudflare-api-token" \
		--from-literal=apiToken="$CF_API_KEY"
	apply_literal_secret "cert-manager" "cloudflare-api-token" \
		--from-literal=apiToken="$CF_API_KEY"
	apply_literal_secret "external-dns" "external-dns-internal-tsig" \
		--from-literal=tsig-secret="$EXT_DNS_TSIG_KEY"
	apply_literal_secret "cert-manager" "cert-manager-tsig" \
		--from-literal=tsig-secret="$CERT_MGR_TSIG_KEY"
}

function ensure_step_ca_files() {
	if [[ -n "${STEP_CA__CERT_FILE:-}" ]]; then
		: "${STEP_CA__KEY_FILE:?STEP_CA__KEY_FILE must be set when STEP_CA__CERT_FILE is set}"
		CERT_FILE=$STEP_CA__CERT_FILE
		KEY_FILE=$STEP_CA__KEY_FILE
		return
	fi

	KEY_FILE="$ROOT_DIR/platform/core/step-ca/certs/dev/root_ca.key"
	CERT_FILE="$ROOT_DIR/platform/core/step-ca/certs/dev/root_ca.crt"

	mkdir -p "$(dirname "$KEY_FILE")"

	if [[ ! -f "$KEY_FILE" ]]; then
		openssl genpkey \
			-algorithm EC \
			-pkeyopt ec_paramgen_curve:P-256 \
			-out "$KEY_FILE"
	fi

	if [[ ! -f "$CERT_FILE" ]]; then
		openssl req -x509 -new \
			-key "$KEY_FILE" \
			-out "$CERT_FILE" \
			-days 7300 \
			-subj "/CN=Aetheric Forge Root CA" \
			-addext "basicConstraints=critical,CA:true" \
			-addext "keyUsage=critical,keyCertSign,cRLSign"
	fi
}

function root_ca_secret() {
	local crt
	local key

	crt=$(indent_file "$CERT_FILE")
	key=$(indent_file "$KEY_FILE")

	cat <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: step-ca-root-ca
  namespace: $STEP_CA_NAMESPACE
type: Opaque
stringData:
  root_ca.crt: |
$crt
  root_ca.key: |
$key
EOF
}

function ca_bundle_secret() {
	local namespace=$1
	local filename="${2:-ca.crt}"
	local crt

	crt=$(indent_file "$CERT_FILE")

	cat <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: step-ca-root-ca
  namespace: $namespace
type: Opaque
stringData:
  $filename: |
$crt
EOF
}

function step_ca_secrets() {
	local namespace="step-ca"

	local provisioner_pwd="$(rand_alnum 48)"
	local pwd="$(rand_alnum 32)"

	cat <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: step-ca-secrets
  namespace: $namespace
type: Opaque
stringData:
  provisioner_password: "$provisioner_pwd"
  password: "$pwd"
EOF
}

function distribute_step_ca_certificates() {
	local root_dir="$ROOT_DIR/platform/core/step-ca/certs/$ENVIRONMENT"
	create_sops_secret "$STEP_CA_NAMESPACE" "step-ca-root-ca" \
		"$root_dir/step-ca-root-ca.enc.yaml" \
		"$(root_ca_secret)"

	create_sops_secret "$STEP_CA_NAMESPACE" "step-ca-secrets" \
		"$root_dir/step-ca-secrets.enc.yaml" \
		"$(step_ca_secrets)"

	local targets=(
		"argocd:$ROOT_DIR/platform/services/argocd/secrets/$ENVIRONMENT/step-ca-root-ca.enc.yaml"
		"$FORGE_DB_NAMESPACE:$ROOT_DIR/platform/services/forge-db/secrets/$ENVIRONMENT/step-ca-root-ca.enc.yaml"
		"$KEYCLOAK_NAMESPACE:$ROOT_DIR/platform/services/forge-keycloak/secrets/$ENVIRONMENT/step-ca-root-ca.enc.yaml"
		"$MINIO_NAMESPACE:$ROOT_DIR/platform/services/minio/secrets/$ENVIRONMENT/step-ca-root-ca.enc.yaml"
		"$VELERO_NAMESPACE:$ROOT_DIR/platform/core/velero/secrets/$ENVIRONMENT/step-ca-root-ca.enc.yaml"
		"$RABBITMQ_NAMESPACE:$ROOT_DIR/platform/services/rabbitmq/secrets/$ENVIRONMENT/step-ca-root-ca.enc.yaml"
		"$FORGE_MONGO_NAMESPACE:$ROOT_DIR/platform/services/forge-mongo/secrets/$ENVIRONMENT/step-ca-root-ca.enc.yaml"
		"$REDIS_NAMESPACE:$ROOT_DIR/platform/services/redis/secrets/$ENVIRONMENT/step-ca-root-ca.enc.yaml"
	)

	local target
	for target in "${targets[@]}"; do
		local namespace=${target%%:*}
		local out_file=${target#*:}

		if [[ "$namespace" == "$MINIO_NAMESPACE" ]] && uses_seaweedfs; then
			continue
		fi

		local filename="ca.crt"
		if [ "$namespace" == "minio" ]; then
			filename="public.crt"
		fi

		create_sops_secret "$namespace" "step-ca-root-ca" \
			"$out_file" \
			"$(ca_bundle_secret "$namespace" "$filename")"
	done
}

function render_velero_bsl() {
	local cert_file=$1
	local ca_cert
	local s3_url="https://s3-dev.int.aethericforge.ca"
	local region="minio"

	ca_cert=$(base64 -w0 <"$cert_file")

	if uses_seaweedfs; then
		s3_url="https://s3.${INTERNAL_DOMAIN}"
		region="us-east-1"
	fi

	cat <<EOF >"$ROOT_DIR/platform/core/velero/overlays/$ENVIRONMENT/backupstoragelocation.yaml"
apiVersion: velero.io/v1
kind: BackupStorageLocation
metadata:
  name: default
  namespace: velero

spec:
  default: true
  provider: aws

  objectStorage:
    bucket: velero
    caCert: $ca_cert

  credential:
    name: cloud-credentials
    key: cloud

  config:
    region: $region
    s3ForcePathStyle: "true"
    s3Url: $s3_url

EOF
}

# True when this cluster's services stage deploys the monitoring stack.
function uses_monitoring() {
	local deployment_root="$ROOT_DIR/clusters/single/$ENVIRONMENT"
	if [[ "${CLOUD:-}" == "civo" || "${CLOUD:-}" == "gcp" ]]; then
		deployment_root="$ROOT_DIR/clusters/single/$CLOUD/$ENVIRONMENT"
	fi

	grep -q 'platform/services/monitoring' "$deployment_root/40-platform-services/kustomization.yaml" 2>/dev/null
}

# True when this cluster's services stage deploys SeaweedFS instead of MinIO.
function uses_seaweedfs() {
	local deployment_root="$ROOT_DIR/clusters/single/$ENVIRONMENT"
	if [[ "${CLOUD:-}" == "civo" || "${CLOUD:-}" == "gcp" ]]; then
		deployment_root="$ROOT_DIR/clusters/single/$CLOUD/$ENVIRONMENT"
	fi

	grep -q 'platform/services/seaweedfs' "$deployment_root/40-platform-services/kustomization.yaml" 2>/dev/null
}

function sops_string_data() {
	local file=$1
	local key=$2

	# SOPS_AGE_KEY holds a path here; sops would read a variable of that name as
	# the key itself, so keep it out of sops' environment.
	env -u SOPS_AGE_KEY SOPS_AGE_KEY_FILE="${SOPS_AGE_KEY/#\~/$HOME}" \
		sops --decrypt --extract "[\"stringData\"][\"$key\"]" "$file"
}

# SeaweedFS only accepts credentials declared in its S3 config, so its
# identities are built from the keys Velero and CNPG were already given.
# Must run after create_velero_secret and create_forge_db_secrets.
function create_seaweedfs_secret() {
	local velero_file="$ROOT_DIR/platform/core/velero/secrets/$ENVIRONMENT/cloud-credentials.enc.yaml"
	local forge_db_file="$ROOT_DIR/platform/services/forge-db/secrets/$ENVIRONMENT/forge-db-backup-s3.enc.yaml"
	local out_file="$ROOT_DIR/platform/services/seaweedfs/secrets/$ENVIRONMENT/seaweedfs-s3-config.enc.yaml"
	local velero_ini velero_key velero_secret forge_db_key forge_db_secret config

	if secret_exists "$SEAWEEDFS_NAMESPACE" "seaweedfs-s3-config" && [[ -f "$out_file" ]]; then
		echo "[Forge] ${SEAWEEDFS_NAMESPACE}/seaweedfs-s3-config already exists; skipping"
		return
	fi

	velero_ini=$(sops_string_data "$velero_file" cloud)
	velero_key=$(sed -n 's/^aws_access_key_id=//p' <<<"$velero_ini")
	velero_secret=$(sed -n 's/^aws_secret_access_key=//p' <<<"$velero_ini")
	forge_db_key=$(sops_string_data "$forge_db_file" access-key-id)
	forge_db_secret=$(sops_string_data "$forge_db_file" secret-access-key)

	config=$(
		jq -n \
			--arg admin_key "$(rand_alnum 16)" --arg admin_secret "$(rand_alnum 32)" \
			--arg velero_key "$velero_key" --arg velero_secret "$velero_secret" \
			--arg forge_db_key "$forge_db_key" --arg forge_db_secret "$forge_db_secret" \
			'def bucket($b): ["Read", "List", "Tagging", "Write"] | map(. + ":" + $b);
			{identities: [
				{name: "admin", credentials: [{accessKey: $admin_key, secretKey: $admin_secret}],
				 actions: ["Admin", "Read", "List", "Tagging", "Write"]},
				{name: "velero", credentials: [{accessKey: $velero_key, secretKey: $velero_secret}],
				 actions: bucket("velero")},
				{name: "forge-db", credentials: [{accessKey: $forge_db_key, secretKey: $forge_db_secret}],
				 actions: bucket("forge-db")}
			]}' | sed 's/^/    /'
	)

	create_sops_secret "$SEAWEEDFS_NAMESPACE" "seaweedfs-s3-config" "$out_file" \
		"$(opaque_secret "$SEAWEEDFS_NAMESPACE" "seaweedfs-s3-config" "  seaweedfs_s3_config: |
$config")"
}

# Encrypts into a temp file outside the repo and copies the result over
# out_file, so a failed or interrupted run never leaves plaintext (or a
# half-written file) in the tree.
function replace_sops_file() {
	local out_file=$1
	local content=$2
	local tmp

	mkdir -p "$(dirname "$out_file")"
	tmp=$(mktemp --suffix=.enc.yaml)
	printf '%s\n' "$content" >"$tmp"
	if ! env -u SOPS_AGE_KEY SOPS_AGE_KEY_FILE="${SOPS_AGE_KEY/#\~/$HOME}" \
		sops --config "$ROOT_DIR/.sops.yaml" --encrypt --in-place "$tmp"; then
		rm -f "$tmp"
		echo "[Forge] could not encrypt $out_file" >&2
		return 1
	fi
	install -m 0644 "$tmp" "$out_file"
	rm -f "$tmp"
}

function seaweedfs_config_file() {
	echo "$ROOT_DIR/platform/services/seaweedfs/secrets/$ENVIRONMENT/seaweedfs-s3-config.enc.yaml"
}

function seaweedfs_has_identity() {
	local name=$1

	sops_string_data "$(seaweedfs_config_file)" seaweedfs_s3_config |
		jq -e --arg n "$name" '.identities[] | select(.name == $n)' >/dev/null
}

# Adds one S3 identity, limited to one bucket, to the SeaweedFS config in git.
# Existing identities are never touched, so the credentials Velero, CNPG and
# the rest already hold keep working. Returns 3 if the name is already taken.
function seaweedfs_add_identity() {
	local name=$1
	local bucket=$2
	local access_key=$3
	local secret_key=$4
	local file current updated

	file=$(seaweedfs_config_file)
	[[ -f "$file" ]] || {
		echo "[Forge] $file not found; create_seaweedfs_secret must run first" >&2
		return 1
	}

	current=$(sops_string_data "$file" seaweedfs_s3_config)
	if jq -e --arg n "$name" '.identities[] | select(.name == $n)' <<<"$current" >/dev/null; then
		return 3
	fi

	updated=$(
		jq --arg n "$name" --arg b "$bucket" --arg k "$access_key" --arg s "$secret_key" \
			'.identities += [{name: $n,
				credentials: [{accessKey: $k, secretKey: $s}],
				actions: (["Read", "List", "Tagging", "Write"] | map(. + ":" + $b))}]' \
			<<<"$current" | sed 's/^/    /'
	)

	replace_sops_file "$file" "$(opaque_secret "$SEAWEEDFS_NAMESPACE" "seaweedfs-s3-config" "  seaweedfs_s3_config: |
$updated")"
}

# create_seaweedfs_client_secret IDENTITY BUCKET NAMESPACE SECRET OUT_FILE
#
# Gives one service its own credentials for one bucket: writes a Secret (keys
# access-key-id and secret-access-key) to OUT_FILE and registers the same pair
# as a SeaweedFS identity limited to BUCKET. Safe to rerun: nothing is
# regenerated once OUT_FILE exists, and if a previous run stopped after writing
# OUT_FILE but before registering the identity, the registration is finished
# from OUT_FILE. After the config reaches the cluster, restart SeaweedFS
# (kubectl -n seaweedfs rollout restart deploy/seaweedfs-all-in-one) so it
# loads the new identity. The bucket itself comes from createBuckets in
# platform/services/seaweedfs/base.
function create_seaweedfs_client_secret() {
	local identity=$1
	local bucket=$2
	local namespace=$3
	local secret_name=$4
	local out_file=$5
	local access_key secret_key rc=0

	if [[ -f "$out_file" ]]; then
		if seaweedfs_has_identity "$identity"; then
			echo "[Forge] ${namespace}/${secret_name} and SeaweedFS identity ${identity} already exist; skipping"
			return
		fi
		access_key=$(sops_string_data "$out_file" access-key-id)
		secret_key=$(sops_string_data "$out_file" secret-access-key)
	else
		if seaweedfs_has_identity "$identity"; then
			echo "[Forge] SeaweedFS identity '${identity}' already exists but ${out_file} does not." >&2
			echo "[Forge] Its secret key cannot be recovered: restore the file, or remove the identity from seaweedfs-s3-config first." >&2
			return 1
		fi
		access_key=$(rand_alnum 16)
		secret_key=$(rand_alnum 32)
		echo "[Forge] creating SeaweedFS client secret ${namespace}/${secret_name} for bucket ${bucket}..."
		replace_sops_file "$out_file" \
			"$(opaque_secret "$namespace" "$secret_name" "  access-key-id: $access_key
  secret-access-key: $secret_key")"
	fi

	seaweedfs_add_identity "$identity" "$bucket" "$access_key" "$secret_key" || rc=$?
	[[ $rc -eq 0 ]] || return $rc
	echo "[Forge] registered SeaweedFS identity ${identity} (bucket ${bucket}); restart SeaweedFS after applying"
}

# Keys are oauth2-proxy's env var names; the sidecar loads them with envFrom.
# The client secret is also registered in Keycloak by
# scripts/keycloak/bootstrap-seaweedfs-console.sh, which reads it back from
# the cluster.
function create_seaweedfs_console_secret() {
	create_sops_secret "$SEAWEEDFS_NAMESPACE" "seaweedfs-console-oauth" \
		"$ROOT_DIR/platform/services/seaweedfs/secrets/$ENVIRONMENT/seaweedfs-console-oauth.enc.yaml" \
		"$(opaque_secret "$SEAWEEDFS_NAMESPACE" "seaweedfs-console-oauth" "  OAUTH2_PROXY_CLIENT_SECRET: $(rand_alnum 32)
  OAUTH2_PROXY_COOKIE_SECRET: $(rand_alnum 32)")"
}

# Grafana's admin login (a break-glass account; people sign in through
# Keycloak), its Keycloak client secret (registered in Keycloak by
# scripts/keycloak/bootstrap-grafana.sh, which reads it back from the cluster),
# and the credentials Loki uses for its log storage.
#
# Loki's storage is an S3-compatible service described in
# platform/services/monitoring/overlays/prod/loki-object-storage.yaml. Its
# credentials (the loki-s3 Secret, keys access-key-id and secret-access-key)
# come from one of two places:
#   - LOKI_S3_ACCESS_KEY_ID and LOKI_S3_SECRET_ACCESS_KEY set in .env: used
#     as given, for any provider you point the ConfigMap at;
#   - otherwise, if this cluster runs SeaweedFS, a key pair is generated and
#     registered as a SeaweedFS identity limited to the loki bucket.
function create_monitoring_secrets() {
	local dir="$ROOT_DIR/platform/services/monitoring/secrets/$ENVIRONMENT"
	local loki_file="$dir/loki-s3.enc.yaml"

	create_sops_secret "$MONITORING_NAMESPACE" "grafana-admin" "$dir/grafana-admin.enc.yaml" \
		"$(opaque_secret "$MONITORING_NAMESPACE" "grafana-admin" "  admin-user: admin
  admin-password: $(rand_alnum 32)")"

	create_sops_secret "$MONITORING_NAMESPACE" "grafana-oauth" "$dir/grafana-oauth.enc.yaml" \
		"$(opaque_secret "$MONITORING_NAMESPACE" "grafana-oauth" "  GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET: $(rand_alnum 32)")"

	if [[ -n "${LOKI_S3_ACCESS_KEY_ID:-}" ]]; then
		require_env LOKI_S3_SECRET_ACCESS_KEY
		create_sops_secret "$MONITORING_NAMESPACE" "loki-s3" "$loki_file" \
			"$(opaque_secret "$MONITORING_NAMESPACE" "loki-s3" "  access-key-id: $LOKI_S3_ACCESS_KEY_ID
  secret-access-key: $LOKI_S3_SECRET_ACCESS_KEY")"
	elif uses_seaweedfs; then
		create_seaweedfs_client_secret loki loki "$MONITORING_NAMESPACE" loki-s3 "$loki_file"
	else
		echo "[Forge] Loki needs storage credentials: set LOKI_S3_ACCESS_KEY_ID and LOKI_S3_SECRET_ACCESS_KEY in .env" >&2
		return 1
	fi
}

function create_minio_secret() {
	local config

	config=$(
		cat <<EOF
  config.env: |
    export MINIO_ROOT_USER="minio-root-$(rand_alnum 8)"
    export MINIO_ROOT_PASSWORD="$(rand_alnum 32)"
    export MINIO_IDENTITY_OPENID_CONFIG_URL="https://sso-dev.aethericforge.ca/realms/int.aethericforge.ca/.well-known/openid-configuration"
    export MINIO_BROWSER_REDIRECT_URL="https://console-dev.int.aethericforge.ca"
    export MINIO_SERVER_URL="https://s3-dev.int.aethericforge.ca"
    export MINIO_IDENTITY_OPENID_CLIENT_ID="minio"
    export MINIO_IDENTITY_OPENID_CLIENT_SECRET="$(rand_alnum 32)"
    export MINIO_IDENTITY_OPENID_DISPLAY_NAME="MinIO"
    export MINIO_IDENTITY_OPENID_SCOPES="openid profile email groups"
    export MINIO_IDENTITY_OPENID_CLAIM_NAME="groups"
EOF
	)

	create_sops_secret "$MINIO_NAMESPACE" "minio-env-configuration" \
		"$ROOT_DIR/platform/services/minio/secrets/$ENVIRONMENT/minio-env-configuration.enc.yaml" \
		"$(opaque_secret "$MINIO_NAMESPACE" "minio-env-configuration" "$config")"
}

function create_velero_secret() {
	local credentials

	credentials=$(
		cat <<EOF
  cloud: |
    [default]
    aws_access_key_id=$(rand_alnum 16)
    aws_secret_access_key=$(rand_alnum 32)
EOF
	)

	create_sops_secret "$VELERO_NAMESPACE" "cloud-credentials" \
		"$ROOT_DIR/platform/core/velero/secrets/$ENVIRONMENT/cloud-credentials.enc.yaml" \
		"$(opaque_secret "$VELERO_NAMESPACE" "cloud-credentials" "$credentials")"
}

function create_forge_db_secrets() {
	local forge_db_secret_dir="$ROOT_DIR/platform/services/forge-db/secrets/$ENVIRONMENT"
	local keycloak_secret_dir="$ROOT_DIR/platform/services/forge-keycloak/secrets/$ENVIRONMENT"
	local backup_s3
	local keycloak_password

	backup_s3=$(
		cat <<EOF
  access-key-id: $(rand_alnum 16)
  secret-access-key: $(rand_alnum 32)
EOF
	)

	create_sops_secret "$FORGE_DB_NAMESPACE" "forge-db-backup-s3" \
		"$forge_db_secret_dir/forge-db-backup-s3.enc.yaml" \
		"$(opaque_secret "$FORGE_DB_NAMESPACE" "forge-db-backup-s3" "$backup_s3")"

	create_sops_secret "$FORGE_DB_NAMESPACE" "forge-cnpg-superuser" \
		"$forge_db_secret_dir/forge-cnpg-superuser.enc.yaml" \
		"$(basic_auth_secret "$FORGE_DB_NAMESPACE" "forge-cnpg-superuser" "postgres" "$(rand_alnum 32)")"

	keycloak_password=$(rand_alnum 32)
	create_sops_secret "$FORGE_DB_NAMESPACE" "keycloak-db" \
		"$forge_db_secret_dir/keycloak-db.enc.yaml" \
		"$(basic_auth_secret "$FORGE_DB_NAMESPACE" "keycloak-db" "keycloak" "$keycloak_password")"
	create_sops_secret "$KEYCLOAK_NAMESPACE" "forge-keycloak-db" \
		"$keycloak_secret_dir/forge-keycloak-db.enc.yaml" \
		"$(basic_auth_secret "$KEYCLOAK_NAMESPACE" "forge-keycloak-db" "keycloak" "$keycloak_password")"
}

function create_keycloak_secrets() {
	create_sops_secret "$KEYCLOAK_NAMESPACE" "forge-keycloak-admin" \
		"$ROOT_DIR/platform/services/forge-keycloak/secrets/$ENVIRONMENT/forge-keycloak-admin.enc.yaml" \
		"$(basic_auth_secret "$KEYCLOAK_NAMESPACE" "forge-keycloak-admin" "admin" "$(rand_alnum 16)")"
}

function create_argocd_secrets() {
	local secret=$(
		cat <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: argocd-keycloak-oidc
  namespace: argocd
  labels:
    app.kubernetes.io/part-of: argocd
type: Opaque
stringData:
  clientSecret: $(rand_alnum 32)
EOF
	)

	create_sops_secret "$ARGOCD_NAMESPACE" "argocd-keycloak-oidc" \
		"$ROOT_DIR/platform/services/argocd/secrets/$ENVIRONMENT/argocd-keycloak-oidc.enc.yaml" \
		"${secret}"
}

function create_mongo_secrets() {
	local admin=$(
		cat <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: forge-mongo-admin
  namespace: forge-mongo
type: Opaque
stringData:
  password: "$(rand_alnum 16)"
EOF
	)

	create_sops_secret "$FORGE_MONGO_NAMESPACE" "forge-mongo-admin" \
		"$ROOT_DIR/platform/services/forge-mongo/secrets/$ENVIRONMENT/forge-mongo-admin.enc.yaml" \
		"${admin}"
}

function create_redis_secrets() {
	local auth=$(
		cat <<EOF
apiVersion: v1
kind: Secret
metadata:
  name: redis-auth
  namespace: redis
type: Opaque
stringData:
  password: "$(rand_alnum 32)"
EOF
	)

	create_sops_secret "$REDIS_NAMESPACE" "redis-auth" \
		"$ROOT_DIR/platform/services/redis/secrets/$ENVIRONMENT/redis-auth.enc.yaml" \
		"${auth}"
}

function create_gitops_artifacts() {
	if ! uses_seaweedfs; then
		create_minio_secret
	fi
	create_velero_secret
	render_velero_bsl "$CERT_FILE"
	create_forge_db_secrets
	if uses_seaweedfs; then
		create_seaweedfs_secret
		create_seaweedfs_console_secret
	fi
	if uses_monitoring; then
		create_monitoring_secrets
	fi
	create_keycloak_secrets
	create_argocd_secrets
	create_mongo_secrets
	create_redis_secrets
}

require_env \
	ENVIRONMENT \
	SOPS_AGE_KEY \
	SSH_REPO_KEY \
	GIT_REPO_URL \
	CF_API_KEY \
	EXT_DNS_TSIG_KEY \
	CERT_MGR_TSIG_KEY

wait_for_cluster
bootstrap_argocd_access
bootstrap_dns_secrets
ensure_step_ca_files
distribute_step_ca_certificates
create_gitops_artifacts

echo "[Forge] Done"
