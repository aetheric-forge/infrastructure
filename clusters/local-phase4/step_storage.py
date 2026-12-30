"""Phase 2 enrollment is external. Only missing Kubernetes objects may be created."""
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import profiles
import storage
from storage import check


def inspect_linux(rec):
    mount = Path(os.environ.get("NFS_MOUNT", ""))
    check(mount.is_absolute(), "set NFS_MOUNT to the direct Linux environment mount")
    host = os.environ.get("FORGE_NFS_SSH")
    if host:
        check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", host), "use a trusted SSH config alias")
        # No kubeconfig, profile or signer goes to the VM. Only validated data and fixed code.
        script = f"""
import json, stat, subprocess, sys
from pathlib import Path
SERVER = {storage.SERVER!r}
{inspect.getsource(storage.StorageError)}
{inspect.getsource(storage.check)}
{inspect.getsource(storage.mount)}
{inspect.getsource(storage.inspect)}
check(sys.platform == 'linux', 'Linux inspection required')
root = Path({str(mount)!r})
rec = {rec!r}
mount(root, rec)
inspect(root, rec)
mount(root, rec)
print('verified')
"""
        result = subprocess.run(["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
                                 host, "python3 -I -"], input=script, text=True,
                                stdout=subprocess.PIPE, timeout=45)
        check(result.returncode == 0 and result.stdout.strip() == "verified",
              "Linux NFS inspection failed; verify mount, marker, permissions and lifecycle")
    else:
        check(sys.platform == "linux", "Hermes requires FORGE_NFS_SSH to the Linux VM")
        storage.mount(mount, rec)
        storage.inspect(mount, rec)
        storage.mount(mount, rec)


def enrollment(live):
    root = Path.home()/".config/aetheric-forge/infrastructure"
    check(root.resolve() == root and root.is_dir() and root.stat().st_uid == os.getuid()
          and not root.stat().st_mode & 0o077, f"enroll private Phase 1 registry at {root}")
    path = root/"profiles.json"
    profiles.private(path)
    registry = profiles.read(path)
    profiles.validate_shared(registry["shared"])
    data = registry["profiles"].get(live.env)
    check(data, "save Phase 1 profile for " + live.env)
    profiles.validate(live.env, data)
    target = data["target"]
    check(target["kube_system_uid"] == live.v["uid"] and
          Path(target["kubeconfig"]) == Path.home()/".kube/config",
          "Phase 1 UID or kubeconfig differs from Phase 4")
    profiles.probe(target, live.v["context"])
    values = profiles.derive(live.env, registry["shared"], data)
    path = root/values["RECOVERY_DIRECTORY"]/"step-ca.json"
    check(path.resolve() == path and path.is_file(), f"restore or enroll private ledger {path}")
    profiles.private(path)
    rec = profiles.read(path)
    storage.validate(values, "step-ca", rec, rec.get("state"))
    try:
        inspect_linux(rec)
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("verify Linux NFS mount, permissions, marker and retained evidence") from exc
    return rec


def bindings(live, contains):
    rec = enrollment(live)
    sc, pv, pvc = storage.manifests(rec)
    name, ns, claim = rec["pv"], rec["namespace"], rec["claim"]
    current = [live.one("sc", rec["storageClass"]), live.one("pv", name),
               live.one("pvc", claim, ns)]
    cls, volume, request = current
    missing = []
    for actual, desired in zip(current, [sc, pv, pvc]):
        if not actual:
            missing.append(desired)
            continue
        # Kubernetes omits false readOnly on a serialized NFS source.
        if desired is pv:
            desired["spec"]["nfs"].pop("readOnly")
            check(not actual["spec"].get("nfs", {}).get("readOnly"), "read-only Step PV")
        check(contains(actual, desired) and not actual["metadata"].get("deletionTimestamp"),
              "conflicting or terminating " + desired["metadata"]["name"] + " — review recovery ledger")
    check(not request.get("spec", {}).get("selector") and
          not any(request.get("spec", {}).get(k) for k in ("dataSource","dataSourceRef")),
          "unexpected Step PVC selector or data source")
    annotations = cls.get("metadata", {}).get("annotations", {})
    check(not any(k.endswith("/is-default-class") and v == "true" for k,v in annotations.items()),
          "retained class must not be default")
    ref = volume.get("spec", {}).get("claimRef", {})
    phase = volume.get("status", {}).get("phase")
    state = request.get("status", {}).get("phase")
    check(phase in (None,"Pending","Available","Bound") and state in (None,"Pending","Bound"),
          "unusable PV/PVC phase — fence writers and review storage recovery")
    if ref.get("uid") or phase == "Bound" or state == "Bound":
        check(ref.get("uid") and ref["uid"] == request.get("metadata", {}).get("uid"),
              "stale claimRef UID — fence writers and review storage recovery")
    for item in json.loads(live.get("pv"))["items"]:
        if item["metadata"]["name"] == name:
            continue
        spec = item["spec"]
        other = spec.get("claimRef", {})
        check((other.get("namespace"), other.get("name")) != (ns, claim)
              and spec.get("nfs", {}).get("path", "").rstrip("/") != rec["path"]
              and item["metadata"].get("annotations", {}).get("aethericforge.ca/volume-id") != rec["volumeId"],
              "another PV reserves the Step claim, path or volume ID")
    for item in json.loads(live.get("pvc", "-A"))["items"]:
        meta = item["metadata"]
        check(item["spec"].get("volumeName") != name or (meta["namespace"],meta["name"]) == (ns,claim),
              "another claim targets the Step PV")
    if missing:
        check(not live.one("deployment", "step-ca", ns),
              "fence and review existing Step deployment before restoring missing bindings")
    writers = []
    for pod in json.loads(live.get("pods", "-A"))["items"]:
        meta = pod["metadata"]
        for vol in pod["spec"].get("volumes", []):
            check(vol.get("nfs", {}).get("path", "").rstrip("/") != rec["path"], "direct Step NFS mount")
            if meta["namespace"] == ns and vol.get("persistentVolumeClaim", {}).get("claimName") == claim:
                writers.append(meta)
    if writers:
        check(len(writers) == 1 and not missing and rec["state"] == "retained",
              "fence competing writers or seal initialized ledger as retained")
        verify_owner(live, writers[0])
    for obj in missing:
        print("  Missing", obj["kind"], obj["metadata"]["name"])
    if not missing and (phase != "Bound" or state != "Bound"):
        print("  Waiting for Step PV and PVC to bind", phase, state)
    return missing, not missing and phase == state == "Bound"


def verify_owner(live, meta):
    for kind in ("ReplicaSet", "Deployment"):
        refs = [r for r in meta.get("ownerReferences", []) if r.get("controller") and r["kind"] == kind]
        check(len(refs) == 1, "unrecognized Step PVC consumer")
        ref = refs[0]
        obj = live.one(kind, ref["name"], "step-ca")
        check(obj and obj["metadata"]["uid"] == ref["uid"], "stale Step writer identity")
        meta = obj["metadata"]
    check(meta["name"] == "step-ca", "foreign Step writer")
