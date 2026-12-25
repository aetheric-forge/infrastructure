"""Additive reconciliation using the internal realm provisioner."""
import argparse
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROLES = json.loads(Path(__file__).with_name("campus-roles.json").read_text())
GROUPS = json.loads(Path(__file__).with_name("campus-groups.json").read_text())


def reconcile_groups(call, records, groups=GROUPS):
    for name, role in groups.items():
        path = "group-by-path/" + quote(name, safe="")
        try:
            group = call(path)
        except HTTPError as error:
            if error.code != 404:
                raise
            call("groups", {"name": name})
            group = call(path)
        if group.get("path") != "/" + name:
            raise ValueError("Unexpected group path for " + name)
        root = "groups/" + group["id"]
        mapping = root + "/role-mappings/realm"
        expected = records[role]
        if any(item["id"] == expected["id"] for item in call(mapping)):
            continue
        # A new mapping also grants access to existing members and descendants.
        if call(root + "/members?max=1") or call(root + "/children?max=1"):
            raise ValueError("Review existing membership before mapping /" + name)
        call(mapping, [expected])


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def reconcile_roles(call, admin="forge-admin", *, check=False, definitions=ROLES):
    """Only access realm role endpoints. Report missing roles and edges in check mode."""
    missing_items = []
    roles = dict(definitions)
    if admin != "forge-admin":
        if admin in roles or not admin or admin.startswith("campus:"):
            raise ValueError("Invalid admin role")
        roles[admin] = roles.pop("forge-admin")
    names = sorted(set(roles).union(*roles.values()))
    records = {}
    for name in names:
        path = "roles/" + quote(name, safe="")
        try:
            records[name] = call(path)
        except HTTPError as error:
            if error.code != 404:
                raise
            if check:
                missing_items.append("role " + name)
                continue
            call("roles", {"name": name})
            records[name] = call(path)
    for name, children in roles.items():
        path = "roles/" + quote(name, safe="") + "/composites"
        present = {role["id"] for role in call(path)} if name in records else set()
        missing = [c for c in children if c not in records or records[c]["id"] not in present]
        if check:
            missing_items.extend(f"{name} -> {child}" for child in missing)
        elif missing:
            call(path, [records[c] for c in missing])
    return records, missing_items


def reconcile(call, clients, admin="forge-admin", mcp_clients=()):
    mcp_clients = set(mcp_clients)
    if not mcp_clients.issubset(clients):
        raise ValueError("MCP clients must be listed in CAMPUS_CLIENTS")
    records, _ = reconcile_roles(call, admin)
    reconcile_groups(call, records)
    reconcile_clients(call, clients, mcp_clients)


def reconcile_clients(call, clients, mcp_clients=(), *, check=False):
    if not clients or not all(clients) or not set(mcp_clients).issubset(clients):
        raise ValueError("Set CAMPUS_CLIENTS and list only those clients in CAMPUS_MCP_CLIENTS")
    changes = []
    for client in dict.fromkeys(clients):
        matches = [c for c in call("clients?" + urlencode({"clientId": client})) if c["clientId"] == client]
        if len(matches) != 1:
            raise ValueError("Provision the client first: " + client)
        client_id = matches[0]["id"]
        audiences = ["campus-governance"]
        if client in mcp_clients:
            audiences.append("campus-mcp")
        for model in missing_audiences(call, client_id, audiences):
            changes.append((client, client_id, model))
    if not check:
        for _, client_id, model in changes:
            call("clients/" + client_id + "/protocol-mappers/models", model)
    return [f"{name} -> {model['config']['included.custom.audience']}" for name, _, model in changes]


def default_mappers(call, client_id):
    root = "clients/" + client_id
    mappers = list(call(root + "/protocol-mappers/models"))
    for scope in call(root + "/default-client-scopes"):
        mappers.extend(call("client-scopes/" + scope["id"] + "/protocol-mappers/models"))
    return mappers


def missing_audiences(call, client_id, audiences):
    mappers = default_mappers(call, client_id)
    for audience in audiences:
        key = audience + "-audience"
        for mapper in mappers:
            config = mapper.get("config", {})
            if (mapper["protocolMapper"] == "oidc-audience-mapper"
                    and config.get("access.token.claim") == "true"
                    and audience in (config.get("included.custom.audience"), config.get("included.client.audience"))):
                break
            if mapper["name"] == key:
                raise ValueError("Conflicting existing client mapper: " + key)
        else:
            yield dict(name=key, protocol="openid-connect", protocolMapper="oidc-audience-mapper",
                       config={"included.custom.audience": audience, "access.token.claim": "true",
                               "id.token.claim": "false"})


def admin_api(env):
    base = env["KEYCLOAK_URL"].rstrip("/")
    if urlsplit(base).scheme != "https":
        raise ValueError("HTTPS required")
    realm = quote(env["KEYCLOAK_REALM"], safe="")
    opener = build_opener(NoRedirect())
    grant = urlencode(dict(grant_type="client_credentials", client_id=env.get("PROVISIONER_CLIENT", "internal-provisioner"),
                           client_secret=env["KEYCLOAK_INTERNAL_PROVISIONER_CLIENT_SECRET"])).encode()
    with opener.open(f"{base}/realms/{realm}/protocol/openid-connect/token", grant, timeout=30) as response:
        token = json.load(response)["access_token"]

    def call(path, data=None):
        req = Request(f"{base}/admin/realms/{realm}/{path}", None if data is None else json.dumps(data).encode(),
                      {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        with opener.open(req, timeout=30) as response:
            return json.load(response) if data is None else None

    return call


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-roles", action="store_true", help="Report missing realm roles and edges without writes")
    mode.add_argument("--roles-only", action="store_true", help="Add missing realm roles and edges, then verify")
    mode.add_argument("--check-audiences", action="store_true", help="Report missing client audiences without writes")
    mode.add_argument("--audiences-only", action="store_true", help="Add missing client audiences, then verify")
    args = parser.parse_args()
    env = os.environ
    call = admin_api(env)
    if args.check_roles or args.roles_only:
        admin = env.get("CAMPUS_ADMIN_ROLE", "forge-admin")
        if args.roles_only:
            reconcile_roles(call, admin)
        records, missing = reconcile_roles(call, admin, check=True)
        for item in missing:
            print("Missing:", item)
        if missing:
            return 1
        print(f"Verified {len(records)} realm roles and {sum(map(len, ROLES.values()))} composite edges")
        return 0
    clients = [c.strip() for c in env.get("CAMPUS_CLIENTS", "").split(",") if c.strip()]
    mcp = [c.strip() for c in env.get("CAMPUS_MCP_CLIENTS", "").split(",") if c.strip()]
    if not clients:
        parser.error("Set CAMPUS_CLIENTS to approved client IDs")
    if args.check_audiences or args.audiences_only:
        if args.audiences_only:
            reconcile_clients(call, clients, mcp)
        missing = reconcile_clients(call, clients, mcp, check=True)
        for item in missing:
            print("Missing:", item)
        if missing:
            return 1
        print("Verified Campus audiences for", ", ".join(clients))
        return 0
    reconcile(call, clients, env.get("CAMPUS_ADMIN_ROLE", "forge-admin"), mcp)


if __name__ == "__main__":
    raise SystemExit(main())
