# Phase 5 QA Keycloak checkpoint · 1 January 2027

The QA operator and single Keycloak instance run 26.8.4. The [QA overlay](../platform/services/forge-keycloak/overlays/qa/) records the live resources. Refresh the [locked chart and operator cache](../clusters/k3d/sources.json) before rendering. The shared 26.6.3 references remain for DEV and PROD. The QA preview holds operator, database, service and application reconciliation. Merging this checkpoint does not install anything.

## Access and trust

- [Administrator console](https://qa-sso.aethericforge.ca/admin/) uses the master realm. The operator bootstrap account is disabled. Preserve the named administrator and recovery access. Do not replay bootstrap scripts.
- [Institutional account](https://qa-sso.aethericforge.ca/realms/int.aethericforge.ca/account/) uses LDAP usernames. The issuer is https://qa-sso.aethericforge.ca/realms/int.aethericforge.ca. Traefik passes SNI through port 8443. Management port 9000 has no external route.
- The public QA root verifies the SSO certificate. The operator mounts two additional public CA bundles in keycloak-system. ConfigMap forge-db-server-ca contains the CNPG server CA from forge-db/forge-db-ca, key ca.crt, as ca.pem. ConfigMap erwin-ldap-ca contains Erwin's directory CA as ca.pem. Verify and refresh these copies on rotation. Never copy a CA private key.
- CNPG owns the retained keycloak database and restricted login. Keep forge-db/keycloak-db and keycloak-system/forge-keycloak-db synchronized. Validate the JDBC verify-full truststore mount on upgrade. [Forge DB recovery constraints](qa-cnpg.md) still apply. External archival writes remain disabled.

## LDAP and authorization

The realm template references Secret erwin-bind by placeholder. It omits directory identities and the initial group list. For a new installation review the POSIX groups and seed realm.groups with names from their cn values before import. The operator import is creation-only. Its completed job and import resource were removed. Updating the Secret does not rotate the provider credential in the live realm.

Erwin federation uses verified LDAPS, read-only UID login, entryUUID, required mail presence and explicit memberUid membership. Full user sync is configured every five minutes. Group sync runs from LDAP into Keycloak. Fifteen groups were observed after the two application groups were created. No role was assigned to the existing forge-admins group.

The [interactive QA script](../scripts/keycloak/qa_oidc_session.py) is for staging only. Run it on Hermes with Python 3 in isolated mode while both clients are disabled. It expects the pinned public root in ~/.config/forge-local-v2/qa-root.crt and a single eligible federated user. It requests the optional kc-admin-api scope using aetheric-provisioner. That service account has realm-admin in the institutional realm. Keep the credential out of Git, logs and application Secrets. Review narrower permissions before automating. The script uses a hidden prompt and no token cache. It syncs groups, verifies both effective memberships, then creates missing definitions and checks existing ones. It does not enable clients or change LDAP.

| Disabled client | Required administrator group | Exact callback |
| --- | --- | --- |
| seaweedfs-console | seaweedfs-admins | https://qa-console.int.aethericforge.ca/oauth2/callback |
| argocd | argocd-admins | https://qa-argocd.int.aethericforge.ca/auth/callback |

Both clients receive the groups scope by default with plain group names. This exposes all effective group names to those clients. The console also has its own audience mapper and S256 PKCE. Argo CD keeps its existing read-only default. Its QA preview grants role:admin only through argocd-admins. Effective memberships were verified through the Admin API. Application tokens, callbacks and denial tests remain open.

## Resume with the SeaweedFS management console

Both private callback names still resolve on Erwin to 192.168.1.40. Verify the intended QA route and certificate before changing each name to Traefik at 192.168.1.230. Preserve the working S3 TCP route and the retained data volume. Review console state requirements, oauth2-proxy trust, network policy and the console deployment hold. Deliver only the console client secret and an independent cookie secret to seaweedfs/seaweedfs-console-oauth. Test the exact callback, audience, groups claim and allowed and denied access before broader rollout. Leave Argo CD disabled until its own checks. Keep Colima at 16 GiB and six CPUs during the rollout.
