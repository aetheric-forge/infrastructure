# Existing-cluster platform • Phase 3

For the deployed QA PostgreSQL operator, storage and recovery limits, see the [CNPG checkpoint](qa-cnpg.md). The shared chart and storage examples below predate this QA deployment.
See the [QA Keycloak checkpoint](qa-keycloak.md) for the deployed operator, federation and pending application callbacks.


## Integration with Phase 4

Use this graph for storage binding, operator review and dependency planning. The [local Phase 4 workflow](../clusters/local-phase4/README.md) owns cert-manager, Step CA ACME, Traefik routes and private ExternalDNS. The original Phase 3 controller and issuer designs below are historical previews. Their holds prevent live reconciliation. Never apply the rendered plan wholesale. Keep public DNS disabled. For the Step CA database use the storage-step-ca component only after enrollment and approval. Do not bootstrap a legacy CA or restore an old root key to a pod.

## Status and scope

The shared deployment root is clusters/k3d/platform.yaml. Its three instances come from the existing dev, qa and prod profiles. scripts/k3d_platform.py renders a dependency graph with concrete resources, prerequisite references and holds. scripts/k3d_reconcile.py processes a single explicitly approved component at a time using the same graph. A rendered plan is not a ready cluster. Unresolved holds deliberately prevent end-to-end deployment. No live validation has been performed.

| Profile | Host | Revision | Public Web | Public SSO | GID |
|---|---|---|---|---|---|
| dev | Vulcan | dev | dev-www.aethericforge.ca | dev-sso.aethericforge.ca | 11001 |
| qa | Hermes | qa | qa-www.aethericforge.ca | qa-sso.aethericforge.ca | 11002 |
| prod | Hermes | main | www.aethericforge.ca | sso.aethericforge.ca | 11003 |

Private S3, RabbitMQ management, Argo and console names follow the same prefix under int.aethericforge.ca. Erwin and the institutional realm are shared names. Private ingress does not publish DNS. Environment-local short Service names and namespace FQDNs eliminate the need for LAN database load balancers for in-cluster traffic. External agent access still requires an approved route. Do not assume LAN access to a ClusterIP.

## Component reconciliation matrix

I = infrastructure, P = aetheric-provisioning, A = administrator, D = application delivery repositories. Legacy paths below are relative to platform/ unless otherwise indicated. Storage-backed services require the independent enrollment and fencing procedures in [storage recovery](storage-recovery.md). Ready criteria include future acceptance checks beyond Kubernetes rollout. A hold means an explicit prerequisite remains unresolved.

| Component | Compose reference | Previous Kubernetes implementation | Required realization and configuration | Durable state | Network | Authentication | Readiness and gaps | Responsibility |
|---|---|---|---|---|---|---|---|---|
| Target | Host and dev-network | CLOUD=local and generic dev stages | Explicit profile, context, API, namespace UID | Private registry and ledger | Existing k3d API | Trusted kubeconfig | Profile probe before each write. Physical placement remains administrative | A + I |
| Networking | Published ports and host aliases | MetalLB and host-network nginx | Reserved private pool, L2 and private ingress class | Reproducible | Node/LAN routing | Webhook and controller RBAC | Check competing K3s controllers, speaker election, route and TLS. Controller retirement hold | A + I |
| Private DNS | Host DNS and extra_hosts | Generated external-dns base | RFC2136 scope, Erwin host, stable private TXT owner | DNS registry external | Private zone and public split view | Dedicated TSIG reference | Zero replicas. Confirm zone ownership, filtering and dry-run records | I Phase 4 |
| Public DNS | External | Cloudflare values | Optional independent controller and annotation filter | External zone | Public only by opt-in | Separate token reference | Zero replicas. No automatic alias or adoption | I Phase 4 |
| Certificates | Host trust and proxy files | cert-manager 1.18.2 and issuer overlays | Controller and CRDs, separate internal and public flows | ACME account and issuer material | Private RFC2136 and public DNS-01 | Independent challenge credentials | Webhook rollout, issuer and actual chain validation pending | I Phase 4 |
| Step CA | Container and root/password files | Root init and local PVC | Phase 2 non-root patch, UID 1000, no forced LAN resolver | step-ca-data, independent CA escrow | Internal service 443 | Original environment keys and passwords | Verify root fingerprint, DB, renewal and trust. No self-issued bootstrap dependency | I + A |
| PostgreSQL | PostgreSQL 17 first-start database script | CNPG and bootstrap Job | CNPG chart 0.24.0, one instance, private RW Service, S3 WAL/base backup | forge-db-1 | forge-db-rw.forge-db.svc.cluster.local | Superuser and S3 Secrets | Ready plus SQL and restore evidence. Adoption and serial gated | I database, P role and schema |
| Database bootstrap | Keycloak owner created at initialization | keycloak-bootstrap-job.yaml creates role if missing | Explicit keycloak-db gate instead of replaying non-rotating Job | PostgreSQL | SQL over internal Service | Match database role and Keycloak Secret | Verify existing DB, grants, login and rotation before startup | P Phase 5 |
| MongoDB | Mongo 8, init bind | MongoDBCommunity 8.0.13 with data override only | Pinned operator 0.12.0, SCRAM and two explicit templates | data-volume and logs-volume | Replica discovery via operator Service | Admin Secret, scoped application accounts | Running plus write and recovery test. NFS lock and dual claim hold | I + P |
| RabbitMQ | Management image, AMQP | Cluster operator and local-path | v2.21.1 operator and single broker, retained class | persistence-rabbitmq-server-0 | Internal AMQP and private management ingress | TLS, broker user, cookie and vhost | AllReplicasReady plus publish, consume and replay. Adoption gated | I + P |
| Redis | Password, AOF and data volume | StatefulSet and local-path template | Direct prebound claim, headless service aligned, effective UID required | data-redis-0 | ClusterIP 6379 | redis-auth | Authenticated PING, verify AOF persistence and consumer rights | I + P |
| S3 | Historical MinIO contract | MinIO dev and SeaweedFS cloud prod | SeaweedFS 4.48.0 existingClaim, single Recreate, embedded IAM and TLS | All-in-one claim, bootstrap Secret escrow | Private S3 ingress, HTTPS upstream 8334 | S3 credentials and trust | Verify master, filer, IAM, index and volumes together. Signed request gate | I storage, P accounts and buckets |
| Console | MinIO console OIDC | OAuth sidecar and admin UI | Separate dependency from S3 readiness, rederive callbacks | Console scratch only if proven reproducible | Private console ingress | Institutional OIDC and allowed group | Verify access and deny cases. If admin /data proves durable, add a separate allocation before enabling | I + P |
| Keycloak | Dev container and two kcadm bootstraps | Operator with fixed dev host | 26.6.3 operator and realm-independent hostname | CNPG database | Private ingress with public name | Bootstrap admin, DB and TLS Secrets | Operator Ready plus issuer discovery, redirects and tokens | I server, P realms and clients |
| Institutional access | Separate internal realm scripts and manual LDAP | No demonstrated automated federation | Keycloak server-side, read-only RFC2307 by UID | Directory external, federation config in PostgreSQL | Erwin encrypted LDAP only | Existing bind identity | Verify exact mappings, groups, sync, login and revoked user. No invented provider values | A directory, P federation |
| Velero | No controller | Prod BSL and legacy namespace schedule | 11.1.1 chart, independent read-only BSL, paused schedule | Local SeaweedFS bucket and repository key escrow | Environment S3 endpoint and CA | cloud-credentials in velero | Available plus inventory and isolated restore. No filesystem backup implicit | I |
| Argo CD | Local Docker delivery controller | Cluster wildcard role and dev-specific OIDC | Infrastructure installs chart 9.7.0, namespace RBAC, no platform Applications | Reproducible desired state, escrow credentials | Private Argo URL | Keycloak OIDC Secret | Rollout, authenticated access and denied platform actions. Application namespace permissions deferred | I installation, D Phase 8 |
| Admin, worker, Web | Bootstrap volumes, external env files | Worker and Admin in production Web overlay, zone-suffixed references | Preserve three storage reservations and agreed public origins only | Three deferred application claims | Web and Admin via future application ingress | Scoped provisioned credentials | No application release. Resolve actual production claim identities and consumer IDs before reconciliation | P and D |

## Dependency graph and ownership

Every requires list in the shared root is authoritative. The following chains explain the principal gates.

- Namespaces unlock independent operator, cert-manager, storage and network work. Storage binding precedes workload creation. Each service has its own storage gate. An unrelated service outage need not block independent components.
- Network review precedes MetalLB, reserved pool and ingress. Step CA uses its retained material directly. Its bootstrap does not require an ACME certificate from itself. Trust depends on Step CA, cert-manager and the approved private DNS view. Public TLS can run independently of Cloudflare record publication.
- Internal TLS and ingress establish the S3 route. Recover SeaweedFS before relying on its repository. Confirm signed access before using Velero or PostgreSQL archival. Neither the console nor Keycloak blocks S3 recovery. On cold recovery, the S3 credential escrow must work without an active identity system.
- CNPG and S3 access precede database readiness. A separate database prerequisite precedes Keycloak. Institutional identities gate the console and Argo. Do not allow client creation or federation reconciliation to become a prerequisite of database bootstrap.
- Velero starts from a read-only location. Schedule activation and PostgreSQL backup writes are separate holds. Argo never installs or reconciles platform resources. No application or GitOps release occurs in this phase.

## Installation and repeatable operation

1. Read [profiles](environment-profiles.md) and [storage](storage-recovery.md). Use a trusted Linux administration environment with Python 3.12+, PyYAML, jsonpatch, Helm 3.18.6 and Kustomize 5.7.1. Storage inspection also requires Linux findmnt and an administrator-mounted export. Hermes macOS mount success is not evidence of a working Linux k3d node mount.
2. Prepare a private cache once. The explicit fetch command contacts only the locked source URLs and checks SHA-256. Offline rendering requires the complete local cache. Do not store profile files, keys or generated plans in this checkout.

       export PLATFORM_CACHE=/absolute/private/chart-cache
       python3 scripts/k3d_sources.py "$PLATFORM_CACHE"
       make platform-render ENVIRONMENT=dev CONTEXT="$DEV_CONTEXT"
       python3 -B -m unittest discover -s scripts/tests -v

3. Use the appropriate saved profile for each environment. Optional settings.private_lb_ips is a list of administrator-reserved individual private IPv4 addresses. No address is inferred. Overlap between registered profiles is rejected. Optional settings.velero_ttl_hours is positive and defaults to 720 per profile. Review retention independently against shared capacity.
4. Inspect the printed private run directory and its platform.json. It wraps resources inside component records to prevent applying a whole preview. Unenrolled identities are incomplete and held. For enrolled bindings pass --bindings DIRECTORY once per reviewed Phase 2 output. The ledger and exact bindings must match. Both Mongo records are required together when supplying identities.

       ./scripts/configure.sh --environment dev --context "$DEV_CONTEXT" platform render \
         --cache "$PLATFORM_CACHE" --bindings "$REDIS_BINDING"

5. Future approved operation only. The platform reconcile subcommand takes the same inputs, --component NAME and --approved-uid UID. Include --mount with the already mounted export when a dependency needs storage. The UID is a safety check, not evidence of approval. Never execute based only on a generated plan. Review the exact host, context, API, UID, clean inventory, mounts, compatibility evidence and effects first. No deployment is currently authorized.
6. Process a reviewed component whose ancestors are ready. The executor checks the transitive closure, stops at any hold, checks live objects and rollout/condition status, verifies prerequisite Secret existence without printing values, and validates target identity immediately before each server-side apply. No forced field acquisition, prune, automatic uninstall or cluster lifecycle actions. Existing namespaces can be shared. Other unmanaged objects require review. Existing claims and reservations must match and are never rewritten. New bindings require independent writer fencing. The mount check is administrator-side only. Never infer client security from that check.
7. On restart, inspect Kubernetes events and failed conditions. Re-render from the same trusted profile, artifact lock and ledgers, then retry only the affected component. New state that has received writes must first be sealed as retained. A failed existing Job, stale UID, changed volume, unauthorized object or field conflict requires review. Do not remove a Job or storage object automatically. Partial application is possible. Apply is not transactional. No automatic downgrade or rollback of stateful resources.
8. For configuration changes review isolated before/after plans. For upgrades also review pinned source checksums, CRD conversion, hooks, storage layouts and compatibility. Re-test the full suite, reserve a rollback window, verify backups and approve changes explicitly. Changing a mutable image tag outside the locked chart can still change runtime behavior. Verify image digests before rollout.
9. For reconstruction use [the retained-data procedure](storage-recovery.md). Fence old writers, re-enroll the replacement UID, verify all mounts and retained records, restore CA and external credentials, recover SeaweedFS then Velero read-only, and only then restore consumers. Keep schedules and automatic IAM/bucket creation disabled. Never use a fresh initialization record to bypass missing retained evidence.

## Remaining decisions

- Kubernetes [retired ingress-nginx](https://kubernetes.io/blog/2025/11/11/ingress-nginx-retirement/) in March 2026. Version 4.13.3 remains a gated compatibility render. Approve a maintained controller and equivalent private TLS routing before use. Do not activate the retired controller on the strength of an offline render.
- MongoDB 0.12.0 HasSeparateDataAndLogsVolumes always returns true. controllers/construct/mongodbstatefulset.go creates two templates, with a 2G logs default. The platform reserves 2 GiB and explicitly sets both classes. Operator pod defaults are UID and fsGroup 2000. The actual primary GID, root-squashed ownership behavior and two-client locks require verification. [MongoDB guidance](https://www.mongodb.com/docs/manual/administration/production-notes/) includes nolock in its NFS discussion. No disabled locking was introduced. Mongo remains blocked until an approved NFSv4.2 test establishes safe behavior.
- Confirm CNPG claim serial, owner labels, WAL and backup restoration. Confirm RabbitMQ persistence naming, broker identity and operator init behavior. Storage precreation for all three operators remains blocked. Inspect the actual controller templates and recovery procedure in an isolated test namespace before removing any of those holds. Direct Redis consumption avoids a second volume template. The Redis key must come from redis-auth and the non-root UID must be enrolled.
- [SeaweedFS 4.48.0](https://seaweedfs.github.io/seaweedfs/helm/seaweedfs-4.48.0.tgz) renders one /data mount and -dir=/data. Prove actual metadata and IAM persistence, including console scratch behavior. Existing /srv/seaweedfs remains excluded. The chart's unused random SFTP Secret and automatic bucket Job are excluded. Preserve existing authenticated S3 access and separately provision velero, forge-db, mongo-backup, loki and scoped application storage only where needed. Do not silently create an empty recovery repository.
- The [Velero AWS compatibility matrix](https://github.com/velero-io/velero-plugin-for-aws) pairs server 1.17 with plugin 1.13.x. This path selects v1.13.0 instead of the older cloud configuration. Confirm SeaweedFS path-style support, CA and exact retained prefix. The paused schedule excludes SeaweedFS, Velero, PVCs, PVs, Pods, Jobs and Secrets. Use independent credential escrow, native DB backups and separately validated NFS content protection. Do not infer physical disaster recovery from backups on Erwin.
- Phase 4 must review RFC2136, private split view, independently optional Cloudflare and issuer inputs. External-dns 1.24.0 is pinned here because the previous base did not pin it. Both controllers render at zero replicas with separate ownership and explicit opt-in. Private DNS owns the shared CRDs. No public record publishing is needed for DNS-01. Confirm trusted SSO/Web chains, S3 upstream trust and service TLS before removing holds.
- Phase 5 must prove scoped database users, buckets, broker grants, registry credentials, federated realm, role mappings, clients and callbacks. The historical bootstrap Job is not replayed. Previous Argo wildcard RBAC and executable repository plugins are excluded. Argo is installed by infrastructure only. Phase 8 supplies application-specific namespace rights and desired-state resources after authorization.
- A hold is a repository-level interlock, not a flag to suppress. Complete the missing integration and replace it with a verified readiness check in a reviewed change. An approved UID never bypasses holds.

### Phase 5 QA S3 access

On Hermes run `python3 scripts/qa_s3_access.py` with the enrolled QA kubeconfig.
The check requires the recorded kube-system UID, a bound SeaweedFS claim and
the three named Secrets. Exit 2 means prerequisites are unconfirmed, including
when Kubernetes denies access. Exit 1 means the check failed. Exit 0 covers
only the selected checks. The default mode prints names and status only.

After retained storage review, SeaweedFS recovery and private route validation,
install boto3 in the operator environment and run
`python3 scripts/qa_s3_access.py --signed /path/to/verified-qa-root.pem`.
Use the independently verified QA root. Signed mode reads the two client
Secrets into memory and lists at most one key per request without printing
object names. Each client must list its own prefix and receive AccessDenied
for the other bucket's tested prefix. An empty prefix can pass the access
test. Independently match the original repository and backup inventory
before clearing s3-access. Keep archival writes and schedules disabled.
This test does not establish write permissions or full IAM isolation.
