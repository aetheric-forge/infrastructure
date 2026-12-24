from urllib.parse import unquote
import unittest
from urllib.error import HTTPError
from bootstrap_campus import reconcile, reconcile_groups, GROUPS, ROLES


class BootstrapTests(unittest.TestCase):
    def test_additive_replay(self):
        roles = {"forge-admin": {"id": "existing-admin"}, "campus:identity:read": {"id": "identity"}}
        edges = {"forge-admin": [{"id": "identity"}]}
        groups = {"federation-envoys": [{"id": "existing-role"}]}
        mappers = []
        writes = []

        def call(path, data=None):
            if data is not None:
                writes.append(path)
            if path.startswith("group-by-path/"):
                name = path.split("/")[1]
                if name not in groups:
                    raise HTTPError(path, 404, "missing", {}, None)
                return dict(id=name, path="/" + name)
            if path == "groups":
                self.assertNotIn(data["name"], groups)
                groups[data["name"]] = []
            elif path.startswith("groups/"):
                if path.endswith("/members?max=1") or path.endswith("/children?max=1"):
                    return []
                self.assertTrue(path.endswith("/role-mappings/realm"))
                mapped = groups[path.split("/")[1]]
                if data is None:
                    return mapped
                mapped.extend(data)
            elif path == "roles":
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
        self.assertEqual(set(GROUPS), set(groups))
        self.assertEqual(set(ROLES) - {"forge-admin"}, set(GROUPS.values()))
        for name, role in GROUPS.items():
            self.assertIn(roles[role], groups[name])
        self.assertEqual(["existing-role", "federation-envoy"], [r["id"] for r in groups["federation-envoys"]])
        writes.clear()
        reconcile(call, ["admin"])
        self.assertEqual([], writes)

    def test_unmapped_populated_group_requires_review(self):
        def call(path, data=None):
            self.assertIsNone(data)
            if path.startswith("group-by-path/"):
                return dict(id="existing", path="/" + path.split("/")[1])
            if path.endswith("/role-mappings/realm"):
                return []
            return [{"id": "member"}]

        with self.assertRaisesRegex(ValueError, "Review existing membership"):
            reconcile_groups(call, {r: {"id": r} for r in ROLES})
