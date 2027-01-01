"""Install alongside storage.py in a root-owned guest directory. Never invoked to prepare by make."""
import ctypes
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import storage
from storage import check


def open_source(root, rec):
    # Resolve the child under AUTH_SYS workload credentials. Keep the exact directory
    # pinned while restoring privilege for mount(2), without resolving the child again.
    groups = os.getgroups()
    try:
        os.setgroups([11000])
        os.setegid(rec["primaryGid"])
        os.seteuid(rec["uid"])
        storage.inspect(root, rec)
        return os.open(root / "step-ca", os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    finally:
        os.seteuid(0)
        os.setegid(0)
        os.setgroups(groups)


def bind(fd, target):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.mount(os.fsencode(f"/proc/self/fd/{fd}"), os.fsencode(target),
                  None, ctypes.c_ulong(4096), None):  # MS_BIND
        raise OSError(ctypes.get_errno(), "Step bind failed")


def expose(fd, target, rec, prepare):
    source = os.fstat(fd)
    check((source.st_ino, source.st_uid, source.st_gid, stat.S_IMODE(source.st_mode)) ==
          (rec["directoryInode"], rec["uid"], rec["gid"], 0o700), "Step source changed")
    check(not target.is_symlink(), "unexpected Step target symlink")
    if prepare and not os.path.ismount(target):
        if not target.exists():
            target.mkdir(mode=0o700)
        meta = target.lstat()
        check(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0 and
              stat.S_IMODE(meta.st_mode) == 0o700 and not any(target.iterdir()),
              "unsafe or occupied Step target")
        bind(fd, target)
    check(os.path.ismount(target) and os.path.samestat(source, target.lstat()),
          "missing or mismatched Step bind mount")


def main(action, env):
    check(action in ("prepare", "verify") and env in ("qa", "prod"), "expected prepare|verify qa|prod")
    path = Path(f"/etc/forge-step/{env}.json")
    info = path.lstat()
    check(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o600,
          "expected root-only enrolled Step ledger")
    rec = json.loads(path.read_text())
    values = dict(ENVIRONMENT=env, **storage.contract(env, storage.SERVER))
    storage.validate(values, "step-ca", rec, rec.get("state"), hermes=True)
    subprocess.run(["/usr/local/sbin/forge-nfs", "verify"], check=True, stdout=sys.stderr)
    root = Path("/Volumes/kubernetes") / env
    storage.mount(root, rec)
    fd = open_source(root, rec)
    try:
        check(os.fstat(fd).st_dev == root.stat().st_dev, "foreign Step filesystem")
        expose(fd, Path(rec["localPath"]), rec, action == "prepare")
        storage.mount(root, rec)
    finally:
        os.close(fd)
    return rec


if __name__ == "__main__":
    record = main(*sys.argv[1:])
    if sys.argv[1] == "verify":
        print(json.dumps(record, sort_keys=True))
