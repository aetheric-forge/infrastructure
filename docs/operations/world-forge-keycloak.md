# World Forge Keycloak configuration

Deploy Web with internal Reader, Creator and Contributor enforcement first.
Check browser access and MCP discovery and query with a current Reader.
Verify denial after revocation in a test environment. Keep the browser groups
mapper and /forge-admins for root administration. Preserve Campus entry,
identity permissions, LDAP memberships and client audiences.

## Retire obsolete realm roles and groups

Save memberships, direct assignments and composite mappings for rollback.
Verify that the five root groups are Keycloak-only and have no children
or unrelated roles. Remove the groups and matching realm roles world-creator,
world-contributor, world-gm, world-player and world-visitor. Also remove
campus:world:create, campus:world:contribute, campus:world:read,
campus:world:campaign:gm and campus:world:campaign:play.
Preserve campus-member and its campus:identity:read permission.

Run `python3 -B scripts/keycloak/bootstrap_world_forge.py --check-retirement`
with the provisioner credential below. Exit 0 means all ten roles and five
groups are absent, 1 lists remaining entries and 2 indicates an error.
Refresh sessions and verify the catalogue again. Restore reviewed mappings
before rolling back to a legacy host.

## Client configuration

From the infrastructure checkout, set CAMPUS_BROWSER_CLIENT to the approved browser client ID. Inject KEYCLOAK_INTERNAL_PROVISIONER_CLIENT_SECRET via the secret manager or enter it at the hidden prompt. Keep credentials out of shell arguments and logs.

```sh
python3 -B scripts/keycloak/bootstrap_world_forge.py --browser-client "$CAMPUS_BROWSER_CLIENT"
```

Review the proposed browser mapper and any requested client audiences before applying.

```sh
python3 -B scripts/keycloak/bootstrap_world_forge.py --browser-client "$CAMPUS_BROWSER_CLIENT" --apply
```

The apply command adds missing definitions and verifies them again. It reuses a compatible direct or default-scope groups mapper. Conflicting mappers require manual review. No roles or groups are provisioned. No memberships, users, client secrets, unrelated roles or Campus admissions are changed. Existing extra grants are preserved. A partial run can be checked and repeated. Refresh the Campus sign-in after changing memberships.

Run offline tests with `python3 -B -m unittest discover -s scripts/keycloak`.

## Optional Campus query audience

For the read-only catalogue pilot, add `--query-client "$APPROVED_MCP_CLIENT"` to the check command and, after review, to the apply command. Repeat the flag per approved OIDC client. This adds only the `campus-institutions` access-token audience to those clients. It grants no membership, role or campaign assignment. Keep the existing MCP audience and verify effective `campus:identity:read` and an institution-wide Reader grant with a fresh token. No query client is selected by default.
