from urllib.parse import unquote
import unittest
from urllib.error import HTTPError
from bootstrap_campus import reconcile, ROLES


class BootstrapTests(unittest.TestCase):
    def test_additive_replay(self):
        roles = {"forge-admin": {"id": "existing-admin"}, "campus:identity:read": {"id": "identity"}}
        edges = {"forge-admin": [{"id": "identity"}]}
        mappers = []
        writes = []

        def call(path, data=None):
            if data is not None:
                writes.append(path)
            if path == "roles":
                name = data["name"]
                self.assertNotIn(name, roles)
                roles[name] = dict(name=name, id=name)
            elif path.startswith("clients?"):
                return [dict(id="client-id", clientId="admin")]
            elif path == "clients/client-id/protocol-mappers/models":
                if data is None:
                    return mappers
                mappers.append(data)
            elif path.endswith("/composites"):
                group = edges.setdefault(path.split("/")[1], [])
                if data is None:
                    return group
                group.extend(data)
            elif path.startswith("roles/"):
                name = unquote(path[6:])
                if name not in roles:
                    raise HTTPError(path, 404, "missing", {}, None)
                return roles[name]
            else:
                self.fail(path)

        reconcile(call, ["admin"])
        self.assertEqual("existing-admin", roles["forge-admin"]["id"])
        self.assertEqual("identity", edges["forge-admin"][0]["id"])
        for role, children in ROLES.items():
            self.assertTrue(set(children) <= {c["id"] for c in edges[role]})
        self.assertEqual({"governance-council-observer", "campus:governance:adr:vote"},
                         set(ROLES["governance-council-member"]))
        self.assertEqual(2, len(mappers))
        writes.clear()
        reconcile(call, ["admin"])
        self.assertEqual([], writes)
