# Keycloak browser administration

The shared platform administration console is https://sso-admin.int.blackcircuit.ca/admin/master/console/ on nginx-private, with step-ca-int-acme TLS. It uses the existing master-realm administrator accounts.

Both public SSO root pages and legacy /admin/master/console bookmarks redirect to this private console. An internal-network/VPN route and trust in the platform CA are required, as for the existing internal application admin sites.

Public SSO ingress remains tenant-scoped: sso.blackcircuit.ca serves its two BlackCircuit realms, and sso.aethericforge.ca serves only int.aethericforge.ca. Public master realm and other tenant realm paths return 404. The private admin ingress serves /admin, /realms/master, /resources, and the root redirect; tenant realm authentication endpoints are not exposed there.

Keycloak hostname is https://sso.blackcircuit.ca and hostname-admin is https://sso-admin.int.blackcircuit.ca. Master realm frontendUrl is also https://sso-admin.int.blackcircuit.ca, so its browser authentication stays on the private host. Tenant frontendUrls retain their respective public SSO hosts.

The production Keycloak manifest is aligned with the running v2beta1 CR, in-cluster PostgreSQL Service, and existing resource settings. Apply the Keycloak CR and changed ingress resources individually; the broader historical overlay has unrelated Secret generators.

## Campus realm roles

Use `scripts/keycloak/campus-roles.json` as the source of truth for composite
realm roles and their direct children. The bootstrap creates all named roles,
including the fine-grained permissions, before linking composites. For example,
`campus-member` includes `campus:identity:read`. The `federation-envoy` role
includes `federation-observer`, which grants `campus:federation:interaction:read`.

Run from the infrastructure checkout with the provisioner secret injected as
`KEYCLOAK_INTERNAL_PROVISIONER_CLIENT_SECRET`. Keep it out of command arguments
and logs. The internal realm on Vulcan uses these non-secret settings.

```sh
export KEYCLOAK_URL=https://sso.aethericforge.ca
export KEYCLOAK_REALM=int.aethericforge.ca
export PROVISIONER_CLIENT=provisioner
python3 -B scripts/keycloak/bootstrap_campus.py --check-roles
```

The check lists every missing role and direct composite relationship. It exits
with 1 for missing definitions and 0 when all required definitions are present.
Review the findings before applying. Adding a child role changes effective
permissions for everyone who already holds the parent, including through groups.
On 24 December 2026 the internal realm was missing `federation-envoy -> federation-observer`.
After restoring that relationship, a fresh envoy token included `campus:federation:interaction:read`.

To apply reviewed additions and check the result in one run, use

```sh
python3 -B scripts/keycloak/bootstrap_campus.py --roles-only
```

Both modes use only realm role endpoints after authentication. They require no
client list and leave groups, client scopes, mappers, user assignments, service
accounts and Campus bindings alone. Existing extra roles and grants are preserved.
Assign roles manually in Keycloak. Repeating the apply command after convergence
performs no writes. Running without either flag invokes the broader setup below.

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
carry `realm_access.roles`, and bearer access tokens also include the
campus-governance audience. Do not disclose token contents in logs.
The Campus writer can bind a verified synced subject separately from an MCP
service account. No LDAP or Unix objects are created by this reconciler.

The Campus reconciler also provisions five top-level Keycloak groups from
`campus-groups.json`. The `/campus-member` group grants the `campus-member`
composite realm role. Its only configured subrole is `campus:identity:read`.
Assign approved users or service accounts explicitly. Membership grants
no Governance or Federation roles and does not create a Campus binding. The four plural groups each grant
their corresponding singular realm role.
Use `/federation-envoys`, `/federation-observers`, `/governance-council-members`
or `/governance-council-observers` as appropriate. Membership is managed separately.
The script leaves direct assignments, unrelated mappings, LDAP and the existing
admin group alone. If a group already has members or children and lacks its
expected mapping, review the affected accounts before granting the role.
Council appointments and active Campus affiliations are still required.

For approved MCP callers, set CAMPUS_MCP_CLIENTS to a comma-separated subset
of CAMPUS_CLIENTS. This adds the campus-mcp access token audience to those
clients. The /campus-member mapping is provisioned independently. Verify the
access token contains the audience and the exact permission in `realm_access.roles`.
Removing a client from this list does not remove an existing mapper.
