"""Read-only storage inspection and static binding generation for existing clusters."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from uuid import UUID

SERVER = "erwin.int.aethericforge.ca"
FILESYSTEM = "ed6c7f1b-238b-41a1-b4b6-7bcdef3270fe"
GROUP = {"dev": 11001, "qa": 11002, "prod": 11003}
OPTIONS = ["nfsvers=4.2", "hard", "proto=tcp", "sec=sys", "resvport"]
# Single instances only. Operator-generated names require confirmation before enrollment.
# namespace, claim, requested GiB, known runtime identity or None
VOLUMES = {
    "step-ca": ("step-ca", "step-ca-data", 2, (1000, 1000)),
    "postgres": ("forge-db", "forge-db-1", 10, (26, 26)),
    "seaweedfs": ("seaweedfs", "seaweedfs-all-in-one-data", 50, None),
    "mongo": ("forge-mongo", "data-volume-forge-mongo-0", 10, None),
    "mongo-logs": ("forge-mongo", "logs-volume-forge-mongo-0", 2, None),
    "rabbitmq": ("rabbitmq", "persistence-rabbitmq-server-0", 10, None),
    "redis": ("redis", "data-redis-0", 5, None),
    "admin": ("aetheric-forge", "aethericforge-admin-data", 1, None),
    "worker": ("aetheric-forge", "aetheric-provisioning-worker-data", 1, None),
    "web": ("aetheric-forge", "aethericforge-web-signin-data", 1, None),
}


class StorageError(ValueError):
    pass


def check(ok, message):
    if not ok:
        raise StorageError(message)


def contract(env, server):
    check(server == SERVER, "NFS host must match Erwin. Review shared profile before continuing.")
    prefix = "" if env == "prod" else env + "-"
    return dict(NFS_HOST=SERVER, NFS_ROOT=f"/srv/kubernetes/{env}", NFS_GID=GROUP[env],
                NFS_FILESYSTEM_UUID=FILESYSTEM, NFS_MOUNT_OPTIONS=OPTIONS,
                STORAGE_CLASS=f"forge-{env}-retained", STORAGE_PROVISIONER="kubernetes.io/no-provisioner",
                STORAGE_RECLAIM="Retain", RECOVERY_DIRECTORY=f"recovery/{env}",
                S3_ENDPOINT=f"https://{prefix}s3.int.aethericforge.ca",
                VELERO_BUCKET="velero", VELERO_PREFIX=f"clusters/{env}")


def record(values, workload):
    ns, claim, size, identity = VOLUMES[workload]
    env = values["ENVIRONMENT"]
    if env == "qa" and workload == "postgres":
        identity = (26, 102)
    return dict(version=1, environment=env, workload=workload, server=SERVER,
                filesystem=FILESYSTEM, export=values["NFS_ROOT"], gid=values["NFS_GID"],
                path=values["NFS_ROOT"] + "/" + workload, pv=f"forge-{env}-{workload}",
                namespace=ns, claim=claim, storageClass=values["STORAGE_CLASS"],
                access="ReadWriteOnce", size=f"{size}Gi", mode="0700",
                uid=identity[0] if identity else None, primaryGid=identity[1] if identity else None,
                directoryInode=None, volumeId=None, state=None, retainedEntries=[],
                approvals=dict(exportPolicy=False, clientSource=False, imageIdentity=False,
                               workloadAccess=False, durability=False, claimName=False,
                               exclusiveOwner=False))


def hermes_step(values):
    env = values["ENVIRONMENT"]
    check(env in ("qa", "prod"), "Hermes Step storage requires QA or PROD")
    rec = record(values, "step-ca")
    check(rec["gid"] == GROUP[env], "environment LDAP GID mismatch")
    rec.update(version=2, uid=GROUP[env], primaryGid=GROUP[env],
               node=f"k3d-aetheric-{env}-server-0", localPath=f"/run/forge-step-{env}")
    return rec


def validate(values, workload, saved, state, *, hermes=False):
    check(not hermes or workload == "step-ca", "invalid Hermes workload")
    expected = hermes_step(values) if hermes else record(values, workload)
    check(state in ("new", "retained") and saved.get("state") == state, "storage lifecycle mismatch")
    check(set(saved) == set(expected), "unexpected recovery record schema")
    for key, value in expected.items():
        if value is not None and key not in ("approvals", "retainedEntries", "state"):
            check(type(saved[key]) is type(value) and saved[key] == value, "recovery mismatch: " + key)
    approvals = saved["approvals"]
    check(type(approvals) is dict and set(approvals) == set(expected["approvals"])
          and all(v is True for v in approvals.values()), "missing administrative or compatibility evidence")
    for key in ("uid", "primaryGid", "directoryInode"):
        check(type(saved[key]) is int and saved[key] > 0, "missing numeric identity: " + key)
    check(max(saved["uid"], saved["primaryGid"]) < 2**32 - 1 and
          not {saved["primaryGid"], saved["uid"]}.intersection({65534}) and
          saved["primaryGid"] not in set(GROUP.values()) - {saved["gid"]}, "unsafe runtime identity")
    check(isinstance(saved["volumeId"], str) and str(UUID(saved["volumeId"])) == saved["volumeId"]
          and UUID(saved["volumeId"]).int != 0, "invalid volume marker")
    entries = saved["retainedEntries"]
    check(type(entries) is list and bool(entries) == (state == "retained") and
          all(isinstance(e, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", e) for e in entries),
          "retained data needs known top-level entries")


def mount(root, rec):
    check(root.is_absolute() and root.resolve(strict=True) == root, "use real absolute mount path")
    result = subprocess.run(["findmnt", "--json", "--mountpoint", str(root),
                             "--output", "TARGET,SOURCE,FSTYPE,OPTIONS"], check=True,
                            text=True, capture_output=True, timeout=10)
    rows = json.loads(result.stdout)["filesystems"]
    check(len(rows) == 1, "ambiguous mount")
    row = rows[0]
    opts = set(row["options"].split(","))
    check(row["target"] == str(root) and row["source"] == SERVER + ":" + rec["export"]
          and row["fstype"] in ("nfs", "nfs4") and
          {"vers=4.2", "hard", "rw", "sec=sys", "proto=tcp"} <= opts
          and not opts.intersection({"soft", "softerr", "nolock", "noresvport", "ro", "softreval",
                                     "local_lock=all", "local_lock=posix", "local_lock=flock"}),
          "wrong NFS export or mount options")


def inspect(root, rec):
    # Never create directories or markers. Keep identity checks outside the workload data.
    info = root.lstat()
    check(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and info.st_gid == rec["gid"]
          and stat.S_IMODE(info.st_mode) == 0o2770, "environment ownership mismatch")
    marker = root / (".forge-" + rec["workload"])
    meta = marker.lstat()
    check(stat.S_ISREG(meta.st_mode) and meta.st_uid == 0 and meta.st_dev == info.st_dev
          and meta.st_nlink == 1 and stat.S_IMODE(meta.st_mode) == 0o444 and meta.st_size <= 256,
          "invalid administrator marker")
    check(marker.read_text().strip() == " ".join(rec[k] for k in ("filesystem", "environment", "workload", "volumeId", "state")),
          "volume identity mismatch")
    data = root / rec["workload"]
    item = data.lstat()
    check(stat.S_ISDIR(item.st_mode) and item.st_dev == info.st_dev and item.st_ino == rec["directoryInode"]
          and item.st_uid == rec["uid"] and item.st_gid == rec["gid"]
          and stat.S_IMODE(item.st_mode) == int(rec["mode"], 8), "workload directory identity mismatch")
    if rec["state"] == "new":
        check(next(data.iterdir(), None) is None, "new volume is not empty")
    else:
        for name in rec["retainedEntries"]:
            entry = (data / name).lstat()
            check(entry.st_dev == info.st_dev and
                  ((stat.S_ISREG(entry.st_mode) and entry.st_size > 0) or
                   (stat.S_ISDIR(entry.st_mode) and next((data / name).iterdir(), None) is not None)),
                  "missing or empty retained evidence")


def manifests(rec):
    sc = rec["storageClass"]
    labels = {"aethericforge.ca/environment": rec["environment"]}
    claim = dict(namespace=rec["namespace"], name=rec["claim"])
    shared = dict(storageClassName=sc, accessModes=[rec["access"]], volumeMode="Filesystem")
    size = {"storage": rec["size"]}
    if rec["version"] == 2:
        affinity = dict(required=dict(nodeSelectorTerms=[dict(matchExpressions=[
            dict(key="kubernetes.io/hostname", operator="In", values=[rec["node"]])])]))
        source = dict(local=dict(path=rec["localPath"]), nodeAffinity=affinity)
    else:
        source = dict(mountOptions=OPTIONS, nfs=dict(server=SERVER, path=rec["path"], readOnly=False))
    return [
        dict(apiVersion="storage.k8s.io/v1", kind="StorageClass", metadata=dict(name=sc, labels=labels),
             provisioner="kubernetes.io/no-provisioner", reclaimPolicy="Retain", volumeBindingMode="Immediate"),
        dict(apiVersion="v1", kind="PersistentVolume",
             metadata=dict(name=rec["pv"], labels=labels,
                           annotations={"aethericforge.ca/volume-id": rec["volumeId"]}),
             spec=dict(**shared, capacity=size, claimRef=claim, persistentVolumeReclaimPolicy="Retain",
                       **source)),
        dict(apiVersion="v1", kind="PersistentVolumeClaim", metadata=dict(**claim, labels=labels),
             spec=dict(**shared, volumeName=rec["pv"], resources=dict(requests=size))),
    ]


def seaweed_values(rec):
    return {"allInOne": dict(enabled=True, replicas=1, updateStrategy={"type": "Recreate"},
                             data=dict(type="existingClaim", claimName=rec["claim"]),
                             podSecurityContext=dict(enabled=True, supplementalGroups=[rec["gid"]],
                                                     runAsUser=rec["uid"], runAsGroup=rec["primaryGid"],
                                                     runAsNonRoot=True))}


def step_patch(rec):
    """Kustomize JSON patch for the existing Step CA Deployment only."""
    pod = "/spec/template/spec"
    init = pod + "/initContainers/0"
    command = """set -eu
umask 077
cd /home/step
"""
    if rec["state"] == "new":
        command += """if [ ! -f config/ca.json ]; then
    [ -z "$(ls -A .)" ] || exit 1
    step ca init --name "$STEP_CA_NAME" --dns "$STEP_CA_DNS" \\
      --root /run/secrets/step-ca-root-ca/root_ca.crt \\
      --key /run/secrets/step-ca-root-ca/root_ca.key \\
      --address :9000 --provisioner "$STEP_CA_PROVISIONER" \\
      --password-file /run/secrets/step-ca/password \\
      --provisioner-password-file /run/secrets/step-ca/provisioner_password \\
      --deployment-type standalone --acme
fi
"""
    command += """for file in config/ca.json certs/root_ca.crt certs/intermediate_ca.crt secrets/intermediate_ca_key; do
    [ -r "$file" ] && [ -s "$file" ] || exit 1
done
cmp certs/root_ca.crt /run/secrets/step-ca-root-ca/root_ca.crt
"""
    if rec["state"] == "retained":
        command += 'test -d db && test -n "$(ls -A db)" || exit 1\n'
    return [
        dict(op="test", path="/metadata/name", value="step-ca"),
        dict(op="test", path=init + "/name", value="init-step-ca"),
        dict(op="test", path=pod + "/volumes/0/persistentVolumeClaim/claimName", value=rec["claim"]),
        dict(op="replace", path=pod + "/securityContext",
             value=dict(runAsNonRoot=True, runAsUser=1000, runAsGroup=1000, supplementalGroups=[rec["gid"]])),
        dict(op="replace", path=init + "/securityContext", value=dict(allowPrivilegeEscalation=False)),
        dict(op="replace", path=init + "/command", value=["/bin/sh", "-ec", command]),
    ]
