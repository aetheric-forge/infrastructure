# Keycloak browser administration

The shared platform administration console is https://sso-admin.int.blackcircuit.ca/admin/master/console/ on nginx-private, with step-ca-int-acme TLS. It uses the existing master-realm administrator accounts.

Both public SSO root pages and legacy /admin/master/console bookmarks redirect to this private console. An internal-network/VPN route and trust in the platform CA are required, as for the existing internal application admin sites.

Public SSO ingress remains tenant-scoped: sso.blackcircuit.ca serves its two BlackCircuit realms, and sso.aethericforge.ca serves only int.aethericforge.ca. Public master realm and other tenant realm paths return 404. The private admin ingress serves /admin, /realms/master, /resources, and the root redirect; tenant realm authentication endpoints are not exposed there.

Keycloak hostname is https://sso.blackcircuit.ca and hostname-admin is https://sso-admin.int.blackcircuit.ca. Master realm frontendUrl is also https://sso-admin.int.blackcircuit.ca, so its browser authentication stays on the private host. Tenant frontendUrls retain their respective public SSO hosts.

The production Keycloak manifest is aligned with the running v2beta1 CR, in-cluster PostgreSQL Service, and existing resource settings. Apply the Keycloak CR and changed ingress resources individually; the broader historical overlay has unrelated Secret generators.

## Campus Governance and Federation

Run the additive reconciler after internal realm bootstrap and client provisioning.
Use the existing internal provisioner credential through the secret manager.
KEYCLOAK_URL is the HTTPS server base, KEYCLOAK_REALM the internal realm name,
KEYCLOAK_INTERNAL_PROVISIONER_CLIENT_SECRET the protected credential, and
CAMPUS_CLIENTS a comma-separated list of the existing admin and authorized
agent clients. PROVISIONER_CLIENT defaults to internal-provisioner and
CAMPUS_ADMIN_ROLE to forge-admin.

```sh
python3 scripts/keycloak/bootstrap_campus.py
python3 -B -m unittest discover -s scripts/keycloak -p test_campus.py
```

Review campus-roles.json before applying. Reconciliation adds missing realm roles,
composites and protocol mappers. No role assignments or existing identity scopes
are changed. A conflicting named mapper stops the run. Check existing composite
grants separately since this operation never removes grants. Assign roles through
the institutional access process. For restricted client scopes, verify the
client's effective role scope includes its approved grants. Verify ID tokens
carry campus_permission, and bearer access tokens also include the
campus-governance audience. Do not disclose token contents in logs.
The Campus writer can bind a verified synced subject separately from an MCP
service account. No LDAP or Unix objects are created by this reconciler.

The Campus reconciler also provisions four top-level Keycloak groups from
`campus-groups.json`. Each plural group grants its singular realm role.
Use `/federation-envoys`, `/federation-observers`, `/governance-council-members`
or `/governance-council-observers` as appropriate. Membership is managed separately.
The script leaves direct assignments, unrelated mappings, LDAP and the existing
admin group alone. If a group already has members or children and lacks its
expected mapping, review the affected accounts before granting the role.
Council appointments and active Campus affiliations are still required.
