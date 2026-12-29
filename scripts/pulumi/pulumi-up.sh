#!/usr/bin/env bash
set -euo pipefail

source "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lib/paths.sh"

set -a
unset CLOUD
source "$ROOT_DIR/.env"
source "$ROOT_DIR/scripts/lib/cloud-only.sh"
[[ -f "$ROOT_DIR/.env.pulumi.generated" ]] && source "$ROOT_DIR/.env.pulumi.generated"
set +a

pulumi stack select "$PULUMI_STACK"
pulumi up -y
