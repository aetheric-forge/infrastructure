"""Additive reconciliation using the internal realm provisioner."""
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROLES = json.loads(Path(__file__).with_name("campus-roles.json").read_text())
GROUPS = json.loads(Path(__file__).with_name("campus-groups.json").read_text())


def reconcile_groups(call, records):
    for name, role in GROUPS.items():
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


def reconcile(call, clients, admin="forge-admin"):
    roles = dict(ROLES)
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
            call("roles", {"name": name})
            records[name] = call(path)
    for name, children in roles.items():
        path = "roles/" + quote(name, safe="") + "/composites"
        present = {role["id"] for role in call(path)}
        missing = [records[c] for c in children if records[c]["id"] not in present]
        if missing:
            call(path, missing)
    reconcile_groups(call, records)
    for client in clients:
        matches = [c for c in call("clients?" + urlencode({"clientId": client})) if c["clientId"] == client]
        if len(matches) != 1:
            raise ValueError("Provision the client first: " + client)
        path = "clients/" + matches[0]["id"] + "/protocol-mappers/models"
        current = {m["name"]: m for m in call(path)}
        for key, mapper, config in [
            ("campus-permissions", "oidc-usermodel-realm-role-mapper",
             {"claim.name": "campus_permission", "multivalued": "true", "jsonType.label": "String",
              "id.token.claim": "true", "access.token.claim": "true", "userinfo.token.claim": "false"}),
            ("campus-governance-audience", "oidc-audience-mapper",
             {"included.custom.audience": "campus-governance", "access.token.claim": "true", "id.token.claim": "false"})
        ]:
            model = dict(name=key, protocol="openid-connect", protocolMapper=mapper, config=config)
            if key not in current:
                call(path, model)
            elif (current[key]["protocolMapper"] != mapper or
                  not config.items() <= current[key]["config"].items()):
                raise ValueError("Conflicting existing client mapper: " + key)


def main():
    env = os.environ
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

    reconcile(call, env["CAMPUS_CLIENTS"].split(","), env.get("CAMPUS_ADMIN_ROLE", "forge-admin"))


if __name__ == "__main__":
    main()
