"""Check a redacted, explicitly selected Hermes administrator context."""
import json
import os
from pathlib import Path
import sys

from local_paths import paths


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify(config, ctx, uid):
    home = Path.home()
    kube = home/".kube/config"
    require(kube.is_file() and kube.resolve() == kube and kube.stat().st_uid == os.getuid()
            and not kube.stat().st_mode & 0o077, "require a private administrator kubeconfig")
    context, = config["contexts"]
    cluster, = config["clusters"]
    user, = config["users"]
    require(config["current-context"] == context["name"] == context["context"]["cluster"]
            == cluster["name"] == ctx, "administrator cluster binding mismatch")
    require(context["context"]["user"] == user["name"] == "admin@" + ctx,
            "administrator credential binding mismatch")
    require(set(user["user"]) == {"client-certificate-data", "client-key-data"}
            and cluster["cluster"].get("certificate-authority-data"),
            "expected embedded administrator certificate and API CA without impersonation")
    # Direct shell entry points also need the QA startup approval.
    path = paths()["FORGE_CONFIG_DIR"]/"qa.json"
    require(path.is_file() and not path.is_symlink() and path.stat().st_uid == os.getuid()
            and not path.stat().st_mode & 0o077, "require a private QA profile")
    profile = json.loads(path.read_text())
    require((profile["environment"], profile["host"], profile["operator"], profile["context"], profile["uid"])
            == ("qa", "hermes", "k8s-qa", ctx, uid), "administrator QA profile mismatch")
    approval = profile.get("startup")
    require(isinstance(approval, str) and approval.strip() not in ("", "pending"),
            "complete QA startup approval in make configure")


if __name__ == "__main__":
    try:
        verify(json.load(sys.stdin), sys.argv[1], sys.argv[2])
    except (ValueError, KeyError, OSError, TypeError) as error:
        raise SystemExit(f"Access denied — {error}") from None
