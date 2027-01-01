# QA PostgreSQL checkpoint · 1 January 2027

Hermes runs one PostgreSQL 17.12 primary in `forge-db`. The [Cluster manifest](../platform/services/forge-db/overlays/qa/cnpg-cluster.yaml) records the deployed spec. Its volume selector is specific to the first instance. Review placement and claim strategy before scaling or replacing it.

Helm release `cnpg` in `cnpg-system` owns the operator and CRDs. Chart 0.30.0 supplies CNPG 1.31.0 for Kubernetes 1.35. Refresh the [locked cache](../clusters/k3d/sources.json) before rendering. The QA platform preview holds reconciliation of the Helm release, database, storage and backups. DEV and PROD still use their existing pins. Never apply the generic storage renderer to this database.

The initial install lost API connectivity under memory pressure. The shared VM now has 16 GiB and six CPUs. Both clusters returned Ready. After CRD registration recovered, Helm revision 2 deployed the original chart. A single idle sample measured 44 MiB for the database pod and 2055 MiB for the QA node including the disposable test cluster. Collect startup, backup and representative application peaks before considering 12 GiB.

## Read-only checks on Hermes

```bash
helm --kube-context k3d-aetheric-qa list -n cnpg-system
kubectl --context k3d-aetheric-qa -n forge-db get cluster.postgresql.cnpg.io forge-db
kubectl --context k3d-aetheric-qa -n forge-db get pvc forge-db-1
kubectl --context k3d-aetheric-qa get pv forge-qa-postgres
colima ssh -- sudo -n python3 -I /usr/local/lib/forge-postgres-qa.py verify
kubectl --context k3d-aetheric-qa -n forge-db exec forge-db-1 -c postgres -- psql -XAt postgres -c 'select system_identifier from pg_control_system(); show data_checksums; show fsync; show full_page_writes; show synchronous_commit;'
```

Expect one healthy primary, all four settings on and a system identifier matching the independent ledger. The private endpoint is `forge-db-rw.forge-db.svc.cluster.local:5432`. An authenticated TLS 1.3 connection with hostname verification passed a temporary table write, read and rollback. Keep credentials out of Git. The default app role is separate from the pending Keycloak role and database.

## Retained storage

CNPG created `forge-db-1` with serial 1 and role PG_DATA. The 10 GiB Retain local PV is reserved to that claim UID on `k3d-aetheric-qa-server-0`. Its path `/run/forge-postgres-qa` is a verified bind of Erwin's QA NFS directory. The capacity request does not enforce an NFS quota. Kubernetes warned that the root group differs from fsGroup. The 0700 volume root is 26:11002 and PGDATA is 26:102. Preserve both.

Treat this database as retained. The original Erwin marker still says `new`. The sealed guest ledger in `/etc/forge-postgres-qa.json` also requires the initialized database identity. Never repeat enrollment or initdb. Coordinate any marker transition with the ledger and verifier. Keep the ledger, live claim UID, guest helper and its SeaweedFS helper dependency under separate custody. Git alone cannot rebuild the bind.

The enabled guest unit `forge-postgres-qa.service` verifies startup identity. Continuous writer fencing and cold boot remain untested. After node restart verify the mount and database identity before resuming clients. On mismatch stop writers and investigate. Never fall back to an empty directory, delete the claim or uninstall the operator as a rollback.

## Recovery limits

The hibernated disposable cluster `pg17-check` passed base backup verification, WAL replay, crash recovery on NFS and a pod replacement. Its bind is runtime-only. Those tests do not provide a backup of Forge DB.

CNPG retains its internal archive command. No external backup target, plugin or schedule is configured. The signed S3 listing was empty. Keep archival writes disabled pending separate authorization. Independent credential escrow, recovery from an off-volume backup and a full VM restart with this database remain open.
