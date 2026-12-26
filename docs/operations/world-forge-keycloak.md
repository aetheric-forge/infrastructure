# World Forge Keycloak configuration

Deploy Web with internal Reader, Creator and Contributor enforcement first.
Check browser access and MCP discovery and query with a current Reader.
Verify denial after revocation in a test environment. Keep the browser groups
mapper and /forge-admins for root administration. Preserve Campus entry,
identity permissions, LDAP memberships and client audiences.

## Retire obsolete realm roles

Inventory the realm and save existing mappings for rollback. Check other clients
and composite parents for dependencies before removal. In the internal realm,
remove the world-visitor inheritance from world-gm and world-player. Keep their
respective campus:world:campaign:gm and campus:world:campaign:play permissions.
Remove the world-creator, world-contributor and world-visitor realm roles,
then campus:world:create, campus:world:contribute and campus:world:read.
Leave directory groups intact. Bootstrap is additive and never deletes roles.

Run `python3 -B scripts/keycloak/bootstrap_world_forge.py --check-retirement`
with the provisioner credential below. Exit 0 means all six are absent, 1 lists
remaining roles and 2 indicates an error. Refresh sessions and verify the
catalogue again. Restore reviewed mappings before rolling back to a legacy host.

## Campaign roles and client configuration

From the infrastructure checkout, set CAMPUS_BROWSER_CLIENT to the approved browser client ID. Inject KEYCLOAK_INTERNAL_PROVISIONER_CLIENT_SECRET via the secret manager or enter it at the hidden prompt. Keep credentials out of shell arguments and logs.

```sh
python3 -B scripts/keycloak/bootstrap_world_forge.py --browser-client "$CAMPUS_BROWSER_CLIENT"
```

Exit 0 means verified, 1 means additions are missing and 2 means an error. Review the planned grants, including any existing holders of identically named roles. Adding a composite affects all existing holders. The groups mapper includes all group paths in the browser ID token. Confirm the intended client and review existing grants before applying.

```sh
python3 -B scripts/keycloak/bootstrap_world_forge.py --browser-client "$CAMPUS_BROWSER_CLIENT" --apply
```

The apply command adds missing definitions and verifies them again. It reuses a compatible direct or default-scope groups mapper. Conflicting mappers and new mappings on populated groups require manual review. No memberships, users, client secrets, unrelated roles or Campus admissions are changed. Existing extra grants are preserved. A partial run can be checked and repeated. Refresh the Campus sign-in after changing memberships.

Run offline tests with `python3 -B -m unittest discover -s scripts/keycloak`.

## Optional Campus query audience

For the read-only catalogue pilot, add `--query-client "$APPROVED_MCP_CLIENT"` to the check command and, after review, to the apply command. Repeat the flag per approved OIDC client. This adds only the `campus-institutions` access-token audience to those clients. It grants no membership, role or campaign assignment. Keep the existing MCP audience and verify effective `campus:identity:read` and an institution-wide Reader grant with a fresh token. No query client is selected by default.
