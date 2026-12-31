# Hermes Step database bind

Hermes QA uses a guest service to restore a dedicated bind inside the pinned server.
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
- Verify the approved QA context and cluster UID with check-access.sh qa on
  Hermes. Record the full container ID from Docker context colima and confirm
  it independently inside the guest. Plan a QA restart window. Do not edit
  Docker state or restart the shared daemon. The QA service runs after Docker.
- In the guest install prepare_step.py, qa_node.py and the same revision of
  scripts/storage.py under /usr/local/lib/forge-step, root-owned 0644 with
  root-owned 0755 ancestors. Review existing files before changing anything.
  Under root-only /etc/forge-step (0700), install the reviewed copy of the
  operator ledger as qa.json and the approved full 64-character lowercase
  container ID as qa.container. Both files must be root-owned 0600. Never
  automatically update the pin after replacement. Keep credentials elsewhere.
- Install forge-step-qa.service under /etc/systemd/system as root-owned 0644.
  This requires guest Python 3.12, pidfds, setns, open_tree and move_mount.
  Run inside the VM as root with the base NFS mounts already verified.

      systemctl daemon-reload
      systemctl enable --now forge-step-qa.service
      journalctl -u forge-step-qa.service -n 20
      /usr/bin/python3 -I /usr/local/lib/forge-step/qa_node.py verify

  The helper opens the enrolled directory as 11002:11002 with group 11000.
  It binds the pinned directory in the VM and clones that mount into the
  server's /run tmpfs. It waits for the pinned process to exit. Systemd retries
  after ten seconds. A missing or replaced server, foreign mount or occupied
  target blocks restoration. Check the journal and run verify, since active
  service status alone is insufficient. Stopping the service does not unmount
  data. Fence writers before investigating any mismatch. Never remove a live
  bind or clear a claim to force a retry.
- In the approved window restart only the pinned QA container and repeat
  verification. Confirm the same container ID and cluster UID, a new process,
  Ready status and automatic restoration. A VM reboot is a separate shared test.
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
  another plan or node restart. A new record with a nonempty directory blocks
  QA bind restoration. Fence and review interrupted initialization.
  The startup gate does not replace ongoing fencing or backup procedures.

PROD requires independent evidence and approval. Its UID and primary GID are
11003, its node is k3d-aetheric-prod-server-0 and its path is /run/forge-step-prod.
PROD still requires a separately reviewed Docker bind. The QA service never prepares PROD.
