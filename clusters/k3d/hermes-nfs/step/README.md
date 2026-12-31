# Hermes Step database bind

This is a proposed installation. The existing VM has the environment mounts only.
Keep the [bridge checks](../README.md) in place. Do not enable forwarding, change
Erwin's export or add anonymous access. The local PV refers to a single NFS-backed
directory on a specific k3d server. Docker and Kubernetes do not perform a second
NFS mount. The existing /storage mount alone is insufficient.

## Acceptance before enrollment

1. Confirm on Erwin that kube-qa has UID and primary GID 11002 and belongs to
   kube-clusters (11000). Check numeric identity independently on each environment.
   AUTH_SYS uses numbers. There is no LDAP password or LDAP client in the pod.
2. In an approved disposable QA fixture, isolate the test from real data. Use an
   empty QA directory with mode 0700 and owner 11002:11002. Test the same
   open_source and expose functions with a disposable marker and test record in a
   separate test tree. Never approve a real ledger to make a test pass. Confirm
   the mount target is on NFS, has the original inode and is directly visible
   inside an isolated Linux k3d server. A mount nested under /storage still
   requires the squashed kubelet to traverse the restricted parent.
3. Exercise a disposable static local PV and prebound claim with a hostname
   selector for that server. Use the pinned Step image as 11002:11002 with
   supplemental group 11000, no fsGroup and no signing material. Check startup,
   write, fsync, exclusive locking, read-back after restart and failure with the
   mount missing. Confirm the server sees a reserved port on 192.168.1.90.
   Check the actual target node before admitting any signer. Remove only the
   test resources. Record evidence for each approval. Stop on any failed check.

## Administrator installation for QA

- Complete [physical enrollment and custody preparation](../../../local-phase4/hermes-step.md).
  Generate the v2 template with make hermes-step-template ENVIRONMENT=qa CONTEXT=k3d-aetheric-qa.
  This is the existing recovery record with pinned LDAP IDs, node and localPath.
  The ordinary storage-template and legacy platform patch commands are for a
  different layout. Never convert a live v1 claim in place. Preserve backups,
  existing reservations, volume UUID and inode during fenced manual review.
- Schedule a shared QA and PROD window. Fence writers and stop Docker and its
  socket. Preserve the VM disk and k3d state. Review differences before installing
  anything. In the guest install this directory's prepare_step.py and the same
  revision of scripts/storage.py in /usr/local/lib/forge-step, root-owned 0644
  under root-owned 0755 directories. Install a root-owned 0600 copy of the
  reviewed operator ledger at /etc/forge-step/qa.json under a root-only 0700
  directory. No key, credential, kubeconfig or certificate belongs there.
- Run the following inside the guest as root with the verified base mounts up.

      /usr/bin/python3 -I /usr/local/lib/forge-step/prepare_step.py prepare qa
      findmnt --mountpoint /run/forge-step-qa

  The helper temporarily uses the workload credentials to inspect and open
  step-ca, then binds the pinned file descriptor with mount privileges. Only the
  empty guest mountpoint can be created. An unexpected source, symlink, nonempty
  target, stale marker or conflicting mount stops preparation. Never unmount a
  live writer. Install qa.conf as /etc/systemd/system/docker.service.d/95-forge-step-qa.conf
  alongside 90-forge-nfs.conf and run systemctl daemon-reload. Check the bind
  survives Docker startup and a VM restart. Failure blocks both clusters.
- The QA server needs a dedicated read-write Docker bind with source and
  destination /run/forge-step-qa, equivalent to the k3d volume argument
  `--volume /run/forge-step-qa:/run/forge-step-qa@server:0` for the QA cluster.
  Do not expose it to PROD. Docker cannot add that bind to a running container
  through a restart. An existing server without it requires a separately
  reviewed node migration with backup and recovery testing. Do not delete or
  recreate the cluster, edit Docker state or change the approved cluster UID.
  Stop if identity or state cannot be preserved.
- Resume only after verifying the original cluster identity, unique Ready
  hostname label, NFS source and inode inside the server.
  Accept only the environment export with filesystem root /step-ca or the exact
  step-ca child source with root /. Hermes reported the latter during the probe.
  The test directory inode was reused after cleanup. Always verify the independent
  administrator marker and ledger UUID. Before rollout, verify kubelet detach with
  the persistent bind still present. The disposable probe retried detach while
  /storage referenced the same filesystem. The operator uses the default Colima VM and Docker context colima.
  Planning runs the fixed guest verify command and compares the entire ledger.
  A missing or invalid bind blocks deployment. No fallback to hostPath or disk.
- After first writes, seal the marker and both ledger copies as retained before
  another plan or Docker restart. A new record with a nonempty directory will
  block even Docker startup. Fence and review interrupted initialization.
  The startup gate does not replace ongoing fencing or backup procedures.

PROD requires independent evidence and approval. Its UID and primary GID are
11003, its node is k3d-aetheric-prod-server-0 and its path is /run/forge-step-prod.
The QA drop-in never prepares PROD.
