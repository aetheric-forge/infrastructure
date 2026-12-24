"""Vulcan Compose one-shot for the existing internal realm."""
import argparse
import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler

from bootstrap_campus import NoRedirect, admin_api, reconcile_clients, reconcile_roles

BASE = "https://sso.aethericforge.ca"
REALM = "int.aethericforge.ca"
ISSUER = BASE + "/realms/" + REALM


def credentials(path):
    values = {}
    for line in path.read_text().splitlines():
        key, sep, value = line.partition("=")
        if sep and key.startswith("Registry__Keycloak__"):
            values[key.removeprefix("Registry__Keycloak__")] = value.strip().strip("\"'")
    if (values.get("Authority") != BASE or values.get("Realm") != REALM
            or values.get("ClientId") != "forge-campus" or not values.get("ClientSecret")):
        raise ValueError("Expected Vulcan internal registry credential")
    return dict(KEYCLOAK_URL=BASE, KEYCLOAK_REALM=REALM, PROVISIONER_CLIENT=values["ClientId"],
                KEYCLOAK_INTERNAL_PROVISIONER_CLIENT_SECRET=values["ClientSecret"])


def wait_for_realm():
    opener = build_opener(ProxyHandler({}), NoRedirect())
    deadline = time.monotonic() + 180
    while True:
        try:
            with opener.open(ISSUER + "/.well-known/openid-configuration", timeout=5) as response:
                if json.load(response)["issuer"] != ISSUER:
                    raise ValueError("Unexpected realm issuer")
                return
        except HTTPError as error:
            if error.code not in (404, 429, 502, 503, 504):
                raise
        except (URLError, TimeoutError):
            pass
        if time.monotonic() >= deadline:
            raise TimeoutError("Internal realm did not become ready")
        time.sleep(3)


def bootstrap(call, clients, mcp, check):
    if not set(mcp).issubset(clients):
        raise ValueError("MCP clients must be listed in CAMPUS_CLIENTS")
    # Resolve every client and check mapper conflicts before any writes.
    if clients:
        reconcile_clients(call, clients, mcp, check=True)
    if not check:
        reconcile_roles(call)
        if clients:
            reconcile_clients(call, clients, mcp)
    records, missing = reconcile_roles(call, check=True)
    if clients:
        missing.extend(reconcile_clients(call, clients, mcp, check=True))
    if missing:
        for item in missing:
            print("Missing:", item)
        return 1
    print(f"Verified {len(records)} realm roles, required composites and {len(clients)} client audience sets")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    env = credentials(Path("/run/secrets/registry"))
    wait_for_realm()
    clients = [s.strip() for s in os.getenv("CAMPUS_CLIENTS", "").split(",") if s.strip()]
    mcp = [s.strip() for s in os.getenv("CAMPUS_MCP_CLIENTS", "").split(",") if s.strip()]
    return bootstrap(admin_api(env), clients, mcp, args.check)


if __name__ == "__main__":
    raise SystemExit(main())
