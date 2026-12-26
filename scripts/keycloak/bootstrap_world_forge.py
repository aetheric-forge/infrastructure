"""Check World Forge access in the internal realm. Use --apply to add missing grants."""
import argparse
from getpass import getpass
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode

from bootstrap_campus import admin_api, default_mappers, missing_audiences, reconcile_groups, reconcile_roles

RETIRED = ("world-visitor", "world-creator", "world-contributor",
           "campus:world:read", "campus:world:create", "campus:world:contribute")
ROLES = {
    "world-gm": ["campus:world:campaign:gm"],
    "world-player": ["campus:world:campaign:play"],
}
GROUPS = {name: name for name in ROLES}
SECRET = "KEYCLOAK_INTERNAL_PROVISIONER_CLIENT_SECRET"
MAPPER = {
    "name": "world-forge-groups",
    "protocol": "openid-connect",
    "protocolMapper": "oidc-group-membership-mapper",
    "config": {"claim.name": "groups", "full.path": "true", "id.token.claim": "true",
               "access.token.claim": "false", "userinfo.token.claim": "false"},
}


def check_retirement(call):
    remaining = []
    for name in RETIRED:
        try:
            call("roles/" + quote(name, safe=""))
        except HTTPError as error:
            if error.code != 404:
                raise
        else:
            remaining.append(name)
    for name in remaining:
        print("Legacy realm role still present:", name)
    return int(bool(remaining))


def inspect(call, client):
    matches = [c for c in call("clients?" + urlencode({"clientId": client})) if c["clientId"] == client]
    if len(matches) != 1 or matches[0].get("protocol") != "openid-connect":
        raise ValueError("Expected one existing Campus browser OIDC client")
    client_id = matches[0]["id"]
    existing = [m for m in default_mappers(call, client_id)
                if m.get("config", {}).get("claim.name") == "groups" or m.get("name") == MAPPER["name"]]
    if existing and (len(existing) != 1 or existing[0].get("protocolMapper") != MAPPER["protocolMapper"]
                     or any(existing[0]["config"].get(k) != MAPPER["config"][k]
                            for k in ("claim.name", "full.path", "id.token.claim"))):
        raise ValueError("Review conflicting groups claim or mapper on the browser client")
    records, missing = reconcile_roles(call, check=True, definitions=ROLES)
    for name, role in GROUPS.items():
        try:
            group = call("group-by-path/" + name)
        except HTTPError as error:
            if error.code != 404:
                raise
            missing.append("group and mapping /" + name)
            continue
        if group.get("path") != "/" + name:
            raise ValueError("Unexpected group path for " + name)
        root = "groups/" + group["id"]
        mapped = call(root + "/role-mappings/realm")
        if role in records and any(item["id"] == records[role]["id"] for item in mapped):
            continue
        if call(root + "/members?max=1") or call(root + "/children?max=1"):
            raise ValueError("Review existing membership before mapping /" + name)
        missing.append("mapping /" + name + " -> " + role)
    if not existing:
        missing.append("full-path groups ID token mapper for " + client)
    return missing, None if existing else client_id


def bootstrap(call, client, apply=False, *, query_clients=()):
    missing, mapper_target = inspect(call, client)
    audience_changes = []
    for name in dict.fromkeys(query_clients):
        if not name.strip() or name == client:
            raise ValueError("Specify a separate approved MCP client for module queries")
        matches = [c for c in call("clients?" + urlencode({"clientId": name})) if c["clientId"] == name]
        if len(matches) != 1 or matches[0].get("protocol") != "openid-connect":
            raise ValueError("Expected one existing OIDC query client")
        target = matches[0]["id"]
        for model in missing_audiences(call, target, ["campus-institutions"]):
            missing.append(name + " -> campus-institutions")
            audience_changes.append((target, model))
    for item in missing:
        print("Missing:", item)
    if missing and apply:
        records, _ = reconcile_roles(call, definitions=ROLES)
        reconcile_groups(call, records, GROUPS)
        if mapper_target:
            call("clients/" + mapper_target + "/protocol-mappers/models", MAPPER)
        for target, model in audience_changes:
            call("clients/" + target + "/protocol-mappers/models", model)
        return bootstrap(call, client, query_clients=query_clients)
    if missing:
        return 1
    print("Verified World Forge roles, groups and browser groups claim.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Add missing definitions and verify")
    parser.add_argument("--check-retirement", action="store_true", help="Check legacy realm role removal without writes")
    parser.add_argument("--browser-client", help="Campus sign-in client ID")
    parser.add_argument("--query-client", action="append", default=[],
                        help="Approved MCP client to receive the campus-institutions audience (repeatable)")
    args = parser.parse_args()
    if args.check_retirement:
        if args.apply or args.browser_client or args.query_client:
            parser.error("Use --check-retirement alone")
    elif not args.browser_client:
        parser.error("Specify --browser-client")
    secret = os.environ.get(SECRET)
    if not secret and sys.stdin.isatty():
        secret = getpass("Keycloak provisioner client secret: ")
    if not secret:
        parser.error("Supply " + SECRET + " from the secret manager")
    call = admin_api({"KEYCLOAK_URL": "https://sso.aethericforge.ca", "KEYCLOAK_REALM": "int.aethericforge.ca",
                      "PROVISIONER_CLIENT": "provisioner", SECRET: secret})
    if args.check_retirement:
        return check_retirement(call)
    return bootstrap(call, args.browser_client, args.apply, query_clients=args.query_client)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, URLError, TimeoutError) as exc:
        print("World Forge bootstrap stopped:", exc, file=sys.stderr)
        raise SystemExit(2)
