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


def verify_hermes(live, rec):
    node, path = rec["node"], rec["localPath"]
    nodes = json.loads(live.get("nodes"))["items"]
    matching = [n for n in nodes if n["metadata"].get("labels", {}).get("kubernetes.io/hostname") == node]
    check(len(matching) == 1 and matching[0]["metadata"]["name"] == node and
          any(c["type"] == "Ready" and c["status"] == "True" for c in matching[0]["status"]["conditions"]),
          "expected a unique ready Hermes Step node " + node)
    docker = ["docker", "--context", "colima"]
    guest = ["colima", "ssh", "--", "sudo", "-n", "/usr/bin/python3", "-I"]
    if live.env == "qa":
        report = json.loads(subprocess.check_output(
            [*guest, "/usr/local/lib/forge-step/qa_node.py", "verify"], text=True, timeout=45))
        check(report.get("record") == rec, "guest and operator Step recovery ledgers differ")
        container = subprocess.check_output(
            [*docker, "inspect", "--format", "{{.Id}}", node], text=True, timeout=15).strip()
        check(re.fullmatch("[0-9a-f]{64}", container) and report.get("container") == container,
              "unexpected QA server container")
        node = container
    else:
        result = subprocess.check_output(
            [*guest, "/usr/local/lib/forge-step/prepare_step.py", "verify", live.env],
            text=True, timeout=45)
        check(json.loads(result) == rec, "guest and operator Step recovery ledgers differ")
        mounts = json.loads(subprocess.check_output(
            [*docker, "inspect", "--format", "{{json .Mounts}}", node], text=True, timeout=15))
        check([m.get("Source") for m in mounts if m["Destination"] == path and
               m["Type"] == "bind" and m["RW"]] == [path], "missing dedicated Step node bind " + path)
    cmd = [*docker, "exec", "--user", f'{rec["uid"]}:{rec["primaryGid"]}', node]
    rows = subprocess.check_output([*cmd, "cat", "/proc/self/mountinfo"], text=True, timeout=15)
    matches = [line.split() for line in rows.splitlines() if line.split()[4] == path]
    check(len(matches) == 1, "missing or stacked Step node mount")
    row = matches[0]
    source = row[row.index("-") + 1:]
    # Linux can report the bound child in the NFS source or the filesystem root.
    # Match both fields together so the parent export alone never qualifies.
    expected = {
        ("/step-ca", rec["server"] + ":" + rec["export"]),
        ("/", rec["server"] + ":" + rec["path"]),
    }
    check(len(source) >= 2 and source[0] == "nfs4" and (row[3], source[1]) in expected
          and {"rw", "nosuid", "nodev", "noexec"} <= set(row[5].split(",")),
          "wrong Step node mount source")
    identity = subprocess.check_output([*cmd, "stat", "-c", "%i:%u:%g:%a", path], text=True, timeout=15)
    check(identity.strip() == f'{rec["directoryInode"]}:{rec["uid"]}:{rec["gid"]}:700',
          "Step directory identity changed inside node")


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
    hermes = live.env in ("qa", "prod")
    if hermes:
        check(rec.get("version") == 2, "fence and review Hermes Step ledger v2 before using local storage")
    storage.validate(values, "step-ca", rec, rec.get("state"), hermes=hermes)
    try:
        if hermes:
            verify_hermes(live, rec)
        else:
            inspect_linux(rec)
    except (OSError, subprocess.SubprocessError) as exc:
        if hermes:
            raise ValueError("verify Colima guest Step helper, guest ledger and dedicated Docker node bind") from exc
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
        if desired is pv and "local" in pv["spec"]:
            spec = actual["spec"]
            check(spec.get("local") == pv["spec"]["local"] and
                  spec.get("nodeAffinity") == pv["spec"]["nodeAffinity"] and
                  not any(k in spec for k in ("mountOptions", "nfs", "hostPath", "csi")),
                  "conflicting Step local PV source or node affinity")
        elif desired is pv:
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
    def check_alias(spec):
        if "localPath" in rec:
            for source in ("local", "hostPath"):
                if source in spec:
                    path = Path(spec[source]["path"])
                    check(".." not in path.parts and all(
                        not path.is_relative_to(root) and not root.is_relative_to(path)
                        for root in (Path(rec["localPath"]), Path("/storage/step-ca"))),
                        "fence overlapping Step local mount")

    for item in json.loads(live.get("pv"))["items"]:
        if item["metadata"]["name"] == name:
            continue
        spec = item["spec"]
        check_alias(spec)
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
            check_alias(vol)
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
