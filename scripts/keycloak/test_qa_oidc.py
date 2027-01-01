"""QA authorization checks without credentials or a live realm."""
import copy
import json
from pathlib import Path
import unittest

import qa_oidc_session as session


class Authorization(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / "platform/services/forge-keycloak/overlays/qa"
        realm = json.loads((path / "realm-template.json").read_text())["spec"]["realm"]
        provider, = realm["components"]["org.keycloak.storage.UserStorageProvider"]
        self.assertEqual(provider["config"]["bindCredential"], ["${ERWIN_PASSWORD}"])
        self.assertEqual(realm["realm"], session.REALM)
        self.assertFalse(realm["registrationAllowed"])
        provider["id"] = "ldap"
        mapper, = [m for m in next(iter(provider["subComponents"].values()))
                   if m["providerId"] == "group-ldap-mapper"]
        mapper["id"] = "mapper"
        self.memberships = [{"path": "/argocd-admins"}, {"path": "/seaweedfs-admins"}]
        self.rows = {
            "": {"realm": realm["realm"], "id": "qa"},
            "components?parent=qa": [provider],
            "components?parent=ldap": [mapper],
            "users?max=100&briefRepresentation=false": [
                {"id": "u", "email": "fixture@example.invalid", "enabled": True, "federationLink": "ldap"}
            ],
            "users/u/groups?max=100": self.memberships,
            "client-scopes": [],
            "clients?clientId=argocd": [],
            "clients?clientId=seaweedfs-console": [],
        }
        self.writes = []

    def api(self, path, data=None, method=None):
        if method:
            self.assertEqual(method, "POST")
            self.assertEqual(path, "user-storage/ldap/mappers/mapper/sync?direction=fedToKeycloak")
            return {"failed": 0}
        if data is None:
            return self.rows[path]
        self.writes.append(path)
        if path == "client-scopes":
            self.rows[path].append(dict(data, id="groups"))
            self.rows["client-scopes/groups/protocol-mappers/models"] = data["protocolMappers"]
        else:
            self.assertEqual(path, "clients")
            name = data["clientId"]
            self.assertFalse(data["enabled"])
            self.assertFalse(data["directAccessGrantsEnabled"])
            self.assertFalse(data["serviceAccountsEnabled"])
            self.assertNotIn("secret", data)
            self.assertIn("groups", data["defaultClientScopes"])
            self.rows["clients?clientId=" + name].append({"id": name})
            self.rows["clients/" + name] = copy.deepcopy(data)

    def test_repeat_and_reject_active_client(self):
        session.run(self.api)
        session.run(self.api)
        self.assertEqual(self.writes, ["client-scopes", "clients", "clients"])
        self.rows["clients/argocd"]["enabled"] = True
        with self.assertRaisesRegex(SystemExit, "mismatch on enabled"):
            session.run(self.api)

    def test_missing_membership(self):
        self.memberships.pop()
        with self.assertRaisesRegex(SystemExit, "Missing effective membership"):
            session.run(self.api)
        self.assertFalse(self.writes)

    def test_no_writable_ldap(self):
        self.rows["components?parent=qa"][0]["config"]["editMode"] = ["WRITABLE"]
        with self.assertRaisesRegex(SystemExit, "Unexpected LDAP"):
            session.run(self.api)
        self.assertFalse(self.writes)
