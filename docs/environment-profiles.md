# Existing k3d clusters • Phase 1

Use Python 3.10+, Make, Bash and kubectl on a Unix administration machine. The profile path never runs Pulumi or edits the current context. These commands enroll and inspect the Phase 1 storage and platform profile. Its private registry is separate from the [Phase 4 deployment profile](../clusters/local-phase4/README.md). Run each on its target host using the same cluster identity. Keep public DNS disabled. Use make configure and make create universe for the local Phase 4 workflow.

## Initial enrollment

Copy docs/profile.example.json outside the checkout into a private directory. Replace every placeholder from authoritative administrator records. Use dev/vulcan, qa/hermes or prod/hermes. Supply a trusted dedicated kubeconfig, exact context, HTTPS API origin with explicit port and the administrator-confirmed UID of the kube-system namespace. Never enroll by blindly trusting whichever cluster is current. The host field checks the approved inventory mapping. It is not physical host attestation. A reconstructed cluster gets a new UID and requires deliberate re-enrollment.

Use absolute paths to nonempty owner-only regular files for kubeconfig and secret references. Keep secret values out of JSON, command lines and Git. Use DNS hostnames for the shared endpoints and an ldap:// URI only for mandatory StartTLS, or ldaps:// for implicit TLS. Public DNS is boolean. Public ACME is disabled, staging or production. Each enabled Cloudflare function needs its own file reference. Disabled public ACME requires separately provided trusted certificates. Staging certificates are for testing.

Example with administrator-supplied values in CONTEXT_NAME and INPUT_PATH:

    make profile-save ENVIRONMENT=dev CONTEXT="$CONTEXT_NAME" PROFILE="$INPUT_PATH"
    make profile-show ENVIRONMENT=dev CONTEXT="$CONTEXT_NAME"
    make profile-render ENVIRONMENT=dev CONTEXT="$CONTEXT_NAME"
    make profile-check ENVIRONMENT=dev CONTEXT="$CONTEXT_NAME"

Save validates structure offline. Show prints derived nonsecret JSON. Render returns a fresh private directory containing derived.json for one run. Never treat rendered data as proof of access. Discard that run directory when no longer needed. Check uses explicit kubeconfig and context for config view and the read-only namespace lookup. It checks referenced file protections, not content, service health, host placement or authorization to apply. Recheck inside any future mutating operation before writing. Never use a previous check as a deployment permit.

Registry location is ~/.config/aetheric-forge/infrastructure/profiles.json. Keep the directory mode 0700 and file 0600. One locked atomic registry holds shared settings once and distinct target and setting records. Use profile-amend instead of profile-save for reviewed changes. For a shared change affecting every environment, review all consumers first and use:

    ./scripts/configure.sh --environment dev --context "$CONTEXT_NAME" save --input "$INPUT_PATH" --amend --replace-shared

The Python entry point supports --directory before the subcommand for an alternate private registry. Keep all three targets in the same registry for collision checks. Preserve trusted enrollment inputs separately. Recover a lost registry by saving reviewed inputs again, then check each live identity. Restoring profile metadata does not restore any service data.

Legacy cloud configuration remains separate. Never point legacy cloud scripts, utility scripts or an ambient kubectl context at k3d to bypass these checks. Existing Compose variable definitions are unchanged.

## Phase 2

The shared nfs_host must be erwin.int.aethericforge.ca. Amend an older shared value explicitly before rendering. Never reuse Phase 1 output pointing to personal storage. Render also writes storage-plan.json with incomplete enrollment templates. See [storage and recovery](storage-recovery.md) for binding, ownership and data recovery requirements.
