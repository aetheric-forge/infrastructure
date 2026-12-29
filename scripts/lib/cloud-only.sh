# Source immediately after loading legacy configuration, before any side effects.
case "${CLOUD:-}" in
    aws|civo|gcp) ;;
    *) echo "Legacy operation requires an explicit cloud provider. For existing k3d clusters use make profile-check." >&2
       exit 1 ;;
esac
