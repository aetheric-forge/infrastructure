# Hermes QA • continue after cert-manager

These are administrator actions for a future approved deployment. No live compatibility or custody approval is implied. Use the repository root on Hermes as k8s-qa or the [approved QA administrator](README.md#hermes-qa-administrator-access). Keep QA and production accounts, credentials, directories, SSH access and backups separate. Keep private publication disabled during this work.

1. Verify k3d-aetheric-qa in owner-only ~/.kube/config. The dedicated operator requires that single context and authenticated user k8s-qa. The approved administrator requires active QA selection and authenticated system:admin. Verify API https://0.0.0.0:34939 and independently recorded kube-system UID 52d6732c-64bc-49e1-ae06-6682fdc50ecd. Retain the Hermes startup persistence and fail-closed approval. Check the [Phase 1 registry](../../docs/environment-profiles.md) against those values. If absent, save the reviewed external profile first. Ensure the operator can list PVs, PVCs and pods cluster-wide, inspect Step owners and objects, and create the approved resources. Restrict Secret access, pod creation and exec in step-ca. Use the existing Phase 4 toolchain plus Python cryptography >=42.

       export ENVIRONMENT=qa CONTEXT=k3d-aetheric-qa
       make profile-check

2. Follow [Erwin enrollment and fencing](../../docs/storage-recovery.md). With separate authorization, test disposable storage from **each actual Linux kubelet** on the Hermes VM. Verify DNS, helper/kernel support, direct child mount, server-observed peer and reserved port through NAT, root squash, UID 1000, primary GID 1000, supplemental group 11002, write, locking, sync and restart durability using the pinned runtime. Neither a macOS mount nor the inspection session establishes node compatibility. Stop if client isolation or fencing cannot be established.

3. Have the Erwin administrator verify the filesystem UUID, export policy and /srv/kubernetes/qa (0:11002, 2770). Enroll only the dedicated step-ca child (1000:11002, 0700). Its contents are the **database itself** mounted at /home/step/db. Never use an old whole-home Step volume, initialization patch or root key. Fence previous writers, check for aliases and other clusters, verify independent backups and record the actual inode and unique volume UUID. For first enrollment only, obtain a blank template with the command below. Restore the authoritative record for existing data. Never infer ownership from a PV.

       make storage-template WORKLOAD=step-ca

   Store the complete approved record at ~/.config/aetheric-forge/infrastructure/recovery/qa/step-ca.json (0600, private directories). Match Erwin's .forge-step-ca marker exactly to the ledger. Use new only for verified empty storage. For retained data verify original CA fingerprints and database consistency, with stable nonempty top-level evidence such as MANIFEST and KEYREGISTRY where present. Review all seven approvals individually. Released PVs, stale claim UIDs, foreign consumers and conflicting objects require manual fenced recovery. Never delete or clear a reservation to retry.

4. Configure a trusted SSH alias with pinned host key and batch access to a Linux inspection account in the QA VM. It needs Python 3, findmnt, traversal group 11002 and access to the 0700 directory as UID 1000. Have the administrator directly mount erwin.int.aethericforge.ca:/srv/kubernetes/qa there with Phase 2 options. Export the actual alias and absolute **Linux** mountpoint in the Hermes shell. Example values follow.

       export FORGE_NFS_SSH=hermes-qa-linux NFS_MOUNT=/mnt/forge-qa

   The workflow sends only inspection code, mount path and the validated ledger over SSH. It checks the mount before and after inspection. On Linux without the SSH alias it inspects locally.

5. Have the custodian supply the reviewed public root and intermediate, independently verified SHA-256 fingerprints over DER, encrypted intermediate PKCS#8 PEM and its password. Keep the root private key offline. No deployment command generates, rotates or recovers keys. Use canonical PEM with LF and final newline. Place only these four files in ~/.config/forge-local-v2/qa-step/ (or under FORGE_CONFIG_DIR), directory 0700, files 0600.

   - intermediate_ca.crt
   - intermediate.sha256 containing lowercase hex without separators
   - intermediate_ca_key with ENCRYPTED PRIVATE KEY armor
   - password containing one printable ASCII line without spaces

   Run make configure with ENVIRONMENT=qa. Preserve the approved startup ID, enter custody, independent recovery and issuer delivery references, absolute public root path and verified root hash. Keep the exports protected and available for comparisons on every run. The chain ConfigMap and signer Secret are immutable and created only if missing. Existing mismatches stop deployment for custody review. Never place credentials in renders, Git or shell arguments.

6. Review the plan, select qa and confirm each requested qa/stage. A plan stops evaluation at the first pending change. Expect manager to skip when healthy. Check forge-qa-retained, forge-qa-step-ca and step-ca/step-ca-data are Bound where applicable and verify actual mount evidence before Step startup. Review the Step image, service, health probe and single Recreate replica.

       make plan universe
       make create universe STAGE=storage-step-ca
       make create universe STAGE=step-material
       make create universe STAGE=step

   After first initialization verify the live mount, database and backup, archive the new record and have the administrator seal both marker and ledger as retained with verified entries before rerunning. If interrupted after writes, perform this review before retrying. Never empty the directory or relabel it new. Inspect rollout events on timeout. Matching objects are left intact.

7. Confirm the private RFC2136 challenge policy for every rendered identifier, including split-view and service names, and private TXT resolution from Step and cert-manager. Record challenge_policy in make configure and deliver cert-manager/cert-manager-qa-tsig with key tsig-secret through the credential system, separate from ExternalDNS. Review the root pin and issuer template. Then run the following to stop after issuer and certificate readiness.

       make plan universe
       make create universe STAGE=trust
       make create universe STAGE=issuer
       make plan universe

   Verify forge-local-v2 and the rendered Certificates are Ready. A full make create universe resumes through these stages and continues to application and DNS gates. Use it only when that wider scope is approved.

## Hermes storage prerequisite

Follow the [shared Colima NFS runbook](../k3d/hermes-nfs/README.md) before enrollment.
Require a successful QA kubelet mount and workload identity check before approving recovery.
