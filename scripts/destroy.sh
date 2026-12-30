#!/usr/bin/env bash
set -euo pipefail

export ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT_DIR/scripts/lib/paths.sh"

unset CLOUD
source "$ROOT_DIR/.env"
source "$ROOT_DIR/scripts/lib/cloud-only.sh"
source "$ROOT_DIR/.env.pulumi.generated"

########################################
# Logging
########################################

log() {
	echo "[destroy] $*"
}

warn() {
	echo "[destroy][warn] $*" >&2
}

fail() {
	echo "[destroy][error] $*" >&2
	exit 1
}

pause_for_operator() {
	local message="$1"

	if [[ -t 0 ]]; then
		read -rp "$message"
	else
		log "$message"
	fi
}

########################################
# Kube API detection (fast TCP probe)
########################################

check_kube_api() {
	timeout 20 kubectl get ns kube-system >/dev/null 2>&1
	return $?
}

########################################
# Teardown steps (plug in your real commands)
########################################

teardown_cluster() {
	log "Tearing down cluster..."
	cd "$CLUSTER_DIR" && pulumi destroy -y || true
	cd "$ROOT_DIR"
}

teardown_foundation() {
	pause_for_operator "[destroy] Disable the local DNS AWS forwarder before WireGuard is destroyed, then press Enter to continue..."
	log "Tearing down foundation..."

	if [ "$CLOUD" == "aws" ]; then
		ASSOC_ID="$(
			aws ec2 describe-addresses \
				--region "$AWS_REGION" \
				--filters "Name=public-ip,Values=${WIREGUARD_PUBLIC_IP}" \
				--query 'Addresses[0].AssociationId' \
				--output text
		)"

		if [[ "$ASSOC_ID" != "None" && "$ASSOC_ID" != "null" && -n "$ASSOC_ID" ]]; then
			aws ec2 disassociate-address \
				--region "$AWS_REGION" \
				--association-id "$ASSOC_ID"
		fi
	fi
	# GCP: the reserved static address is a plain pulumi_gcp.compute.Address
	# resource (no separate association resource to detach first), so
	# `pulumi destroy` below releases it in dependency order on its own.
	cd "$FOUNDATION_DIR" && pulumi destroy -y || true
	cd "$ROOT_DIR"
	pause_for_operator "[destroy] WireGuard foundation resources are destroyed. Confirm local DNS is stable, then press Enter to finish..."
}

########################################
# GitOps unwind (safe)
########################################

delete_phase() {
	local overlay="$1"
	local label="$2"

	log "Deleting $label..."
	kustomize build --enable-helm --enable-alpha-plugins --enable-exec "$overlay" | kubectl delete -f - --ignore-not-found=true ||
		fail "$label delete failed"
}

destroy_platform_bootstrap() {
	if check_kube_api; then
		log "Cluster reachable → unwinding GitOps resources..."
		log "🧹 Purging DNS01 artifacts..."
		kubectl delete cert,certificaterequest --all -A || true
		sleep 5
	else
		log "Cluster API unreachable → skipping GitOps unwind"
	fi

	log "Destroying platform bootstrap substrate"

	delete_phase \
		"$ROOT_DIR/clusters/single/dev/40-platform-services" \
		"platform-services"

	delete_phase \
		"$ROOT_DIR/clusters/single/dev/30-platform-operators" \
		"platform-operators"

	delete_phase \
		"$ROOT_DIR/clusters/single/dev/20-platform-config" \
		"platform-config"

	delete_phase \
		"$ROOT_DIR/clusters/single/dev/10-platform-core" \
		"platform-core"
}

########################################
# Main sequence
########################################
wait_until_empty() {
	local kind="$1"

	while [[ -n "$(kubectl get "$kind" -A --no-headers 2>/dev/null)" ]]; do
		sleep 1
	done
}

main() {
	log "Starting destroy sequence"

	# Step 1 — unwind GitOps while cluster still exists
	destroy_platform_bootstrap

	# Step 2 — kill cluster
	teardown_cluster

	# Step 4 — perform required DNS mutation (critical ordering)
	#update_resolv

	# Step 5 — tear down base infrastructure
	teardown_foundation

	log "Destroy complete"
}

main "$@"
