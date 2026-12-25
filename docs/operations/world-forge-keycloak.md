# World Forge Keycloak bootstrap

Use the existing provisioner service account in int.aethericforge.ca. The script requests a client-credentials token over HTTPS at sso.aethericforge.ca. It uses the existing internal realm admin API helper. Use the **browser** application’s Keycloak client ID from Campus sign-in configuration for the mapper. This differs from the provisioner credential.

| Root group and composite realm role | Effective permissions |
| --- | --- |
| world-visitor | campus:world:read |
| world-creator | campus:world:read, campus:world:create |
| world-contributor | campus:world:read, campus:world:contribute |
| world-gm | campus:world:read, campus:world:campaign:gm |
| world-player | campus:world:read, campus:world:campaign:play |

Game Room belongs to World Forge. The two campaign groups indicate eligibility. Each requires a separate assignment in a campaign before accessing its private material. Neither implies the other, world creation or Genesis editing. Existing extra grants are preserved. Check those separately. Campaign operations are not enabled by this bootstrap.

Both write roles include the visitor role. Assign both groups to a person who needs both operations. Campus checks the groups claim and active World Forge participation for writes. Assigning only a realm role does not establish membership or admission. Reading remains open to authenticated users unless WorldForge__RequireVisitorGroup=true.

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

For the read-only catalogue pilot, add `--query-client "$APPROVED_MCP_CLIENT"` to the check command and, after review, to the apply command. Repeat the flag per approved OIDC client. This adds only the `campus-institutions` access-token audience to those clients. It grants no membership, role or campaign assignment. Keep the existing MCP audience and verify effective `campus:identity:read` and `campus:world:read` with a fresh token. No query client is selected by default.
