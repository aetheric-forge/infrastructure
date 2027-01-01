"""Restore a single QA bind in the pinned k3d server's private mount namespace."""
import ctypes
import json
import os
from pathlib import Path
import re
import select
import stat
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare_step
from storage import check

NODE = "k3d-aetheric-qa-server-0"
TARGET = Path("/run/forge-step-qa")
PIN = Path("/etc/forge-step/qa.container")
UNIT = "forge-step-qa.service"


def identity():
    meta = PIN.lstat()
    check(stat.S_ISREG(meta.st_mode) and meta.st_uid == 0 and
          stat.S_IMODE(meta.st_mode) == 0o600, "invalid QA pin permissions")
    pin = PIN.read_text().strip()
    check(re.fullmatch("[a-f0-9]{64}", pin), "invalid QA container ID")
    fields = subprocess.check_output(
        ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock", "inspect", "--type", "container",
         "--format", "{{.Id}} {{.State.Running}} {{.State.Pid}} {{.Name}}", NODE],
        text=True, timeout=10).split()
    check(len(fields) == 4 and fields[:2] == [pin, "true"] and fields[3] == "/" + NODE
          and int(fields[2]) > 1, "QA server absent, stopped or replaced")
    return int(fields[2]), pin


def checked_fd(result):
    if result < 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    return result


def attach(proc, source, prepare):
    ns = os.open(proc / "ns/mnt", os.O_RDONLY)
    check(os.fstat(ns).st_ino != os.stat("/proc/self/ns/mnt").st_ino, "shared VM namespace")
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    run = os.open(proc / "root/run", flags)
    rows = [line.split() for line in (proc / "mountinfo").read_text().splitlines()]
    check(any(r[4] == "/run" and r[r.index("-")+1] == "tmpfs" for r in rows), "missing QA tmpfs")
    mounts = [r for r in rows if r[4] == str(TARGET)]
    check(len(mounts) <= 1, "stacked QA mounts")
    if not mounts:
        check(prepare, "missing QA node bind")
        # Clone only the pinned directory. Never resolve a workload path as root.
        libc = ctypes.CDLL(None, use_errno=True)
        empty_path, clone = 0x1000, 1
        tree = checked_fd(libc.open_tree(source, b"", empty_path | clone | os.O_CLOEXEC))
        os.setns(ns)
        # Refuse existing paths. An interrupted attempt leaves an inaccessible
        # placeholder for manual review, never a writable empty data directory.
        os.mkdir(TARGET.name, 0, dir_fd=run)
        dest = os.open(TARGET.name, flags, dir_fd=run)
        from_empty, to_empty = 0x04, 0x40
        checked_fd(libc.move_mount(tree, b"", dest, b"", from_empty | to_empty))
    data = os.stat(TARGET.name, dir_fd=run, follow_symlinks=False)
    check(os.path.samestat(os.fstat(source), data), "foreign QA node bind")


def main(action):
    check(action in ("restore", "verify"), "expected restore or verify")
    prepare = action == "restore"
    pid, pin = identity()
    process = os.pidfd_open(pid)
    proc = Path("/proc") / str(pid)
    rec = prepare_step.main("prepare" if prepare else "verify", "qa")
    source = os.open(TARGET, os.O_DIRECTORY | os.O_PATH | os.O_NOFOLLOW)
    st = os.fstat(source)
    check((st.st_ino, st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) ==
          (rec["directoryInode"], 11002, 11002, 0o700) and
          st.st_dev == os.stat("/Volumes/kubernetes/qa").st_dev, "QA source changed")
    check(identity() == (pid, pin), "QA changed during inspection")
    poll = select.poll()
    poll.register(process, select.POLLIN)
    check(not poll.poll(0), "QA exited")
    child = os.fork()
    if child == 0:
        attach(proc, source, prepare)
        os._exit(0)
    check(os.waitpid(child, 0)[1] == 0, "QA node mount check failed")
    check(identity() == (pid, pin) and not poll.poll(0), "QA restarted during bind")
    if prepare:
        print("Verified QA Step bind for PID", pid, flush=True)
        poll.poll()  # systemd restarts this process when the pinned node exits
    else:
        subprocess.run(["systemctl", "is-active", "--quiet", UNIT], check=True)
        print(json.dumps(dict(container=pin, record=rec)))


if __name__ == "__main__":
    main(sys.argv[1])
