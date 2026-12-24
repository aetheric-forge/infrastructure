from urllib.parse import unquote
import unittest
from urllib.error import HTTPError
from bootstrap_campus import reconcile, reconcile_groups, GROUPS, ROLES


class BootstrapTests(unittest.TestCase):
    def test_identity_role_created_without_mcp_clients(self):
        self.check_replay(False)

    def test_additive_replay(self):
        self.check_replay(True)

    def check_replay(self, existing_identity):
        roles = {"forge-admin": {"id": "existing-admin"}, "campus:identity:read": {"id": "identity"}}
        edges = {"forge-admin": [{"id": "identity"}]}
        if not existing_identity:
            del roles["campus:identity:read"]
            edges["forge-admin"] = []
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
            elif path == "clients/client-id/default-client-scopes":
                return []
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
        if existing_identity:
            self.assertEqual("identity", edges["forge-admin"][0]["id"])
        else:
            self.assertNotIn(roles["campus:identity:read"], edges["forge-admin"])
        for role, children in ROLES.items():
            self.assertTrue({roles[child]["id"] for child in children} <= {c["id"] for c in edges[role]})
        self.assertEqual({"governance-council-observer", "campus:governance:adr:vote"},
                         set(ROLES["governance-council-member"]))
        self.assertEqual(1, len(mappers))
        self.assertEqual(set(GROUPS), set(groups))
        self.assertEqual(["campus:identity:read"], ROLES["campus-member"])
        self.assertEqual([roles["campus:identity:read"]], edges["campus-member"])
        self.assertEqual([roles["campus-member"]], groups["campus-member"])
        self.assertEqual(set(ROLES) - {"forge-admin"}, set(GROUPS.values()))
        for name, role in GROUPS.items():
            self.assertIn(roles[role], groups[name])
        self.assertEqual(["existing-role", "federation-envoy"], [r["id"] for r in groups["federation-envoys"]])
        writes.clear()
        reconcile(call, ["admin"])
        self.assertEqual([], writes)
        reconcile(call, ["admin"], mcp_clients=["admin"])
        self.assertIn("campus:identity:read", roles)
        self.assertEqual("campus-mcp", mappers[-1]["config"]["included.custom.audience"])
        writes.clear()
        reconcile(call, ["admin"], mcp_clients=["admin"])
        self.assertEqual([], writes)
        with self.assertRaises(ValueError):
            reconcile(call, ["admin"], mcp_clients=["unknown"])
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
            reconcile_groups(call, {r: {"id": r} for r in GROUPS.values()})

    def test_existing_default_scope_audience_is_reused(self):
        from bootstrap_campus import missing_audiences
        data = {
            "clients/id/protocol-mappers/models": [],
            "clients/id/default-client-scopes": [{"id": "shared"}],
            "client-scopes/shared/protocol-mappers/models": [
                {"name": "campus-mcp", "protocolMapper": "oidc-audience-mapper",
                 "config": {"access.token.claim": "true", "included.custom.audience": "campus-mcp"}}
            ]
        }
        self.assertEqual([], list(missing_audiences(data.__getitem__, "id", ["campus-mcp"])))

    def test_roles_only_check_apply_and_replay(self):
        from bootstrap_campus import reconcile_roles
        roles = {}
        edges = {}
        writes = []

        def call(path, data=None):
            self.assertEqual("roles", path.split("/")[0])
            if data is not None:
                writes.append(path)
            if path == "roles":
                name = data["name"]
                roles[name] = dict(name=name, id="id-" + name)
                return
            name = unquote(path.split("/")[1])
            if name not in roles:
                raise HTTPError(path, 404, "missing", {}, None)
            if not path.endswith("/composites"):
                return roles[name]
            if data is None:
                return edges.get(name, [])
            edges.setdefault(name, []).extend(data)

        _, missing = reconcile_roles(call, check=True)
        self.assertIn("role campus:identity:read", missing)
        self.assertIn("campus-member -> campus:identity:read", missing)
        self.assertFalse(writes)
        reconcile_roles(call)
        self.assertEqual([roles["campus:identity:read"]], edges["campus-member"])
        edges["federation-envoy"].remove(roles["federation-observer"])
        edges["forge-admin"].append(dict(id="existing"))
        writes.clear()
        self.assertEqual(["federation-envoy -> federation-observer"], reconcile_roles(call, check=True)[1])
        self.assertFalse(writes)
        reconcile_roles(call)
        self.assertEqual(["roles/federation-envoy/composites"], writes)
        self.assertIn(dict(id="existing"), edges["forge-admin"])
        writes.clear()
        self.assertEqual([], reconcile_roles(call, check=True)[1])
        reconcile_roles(call)
        self.assertFalse(writes)

    def test_audience_only_reuses_shared_mcp_and_adds_governance_once(self):
        from bootstrap_campus import reconcile_clients
        direct = []
        routes = {
            "clients?clientId=agent": [dict(clientId="agent", id="id")],
            "clients/id/protocol-mappers/models": direct,
            "clients/id/default-client-scopes": [{"id": "shared"}],
            "client-scopes/shared/protocol-mappers/models": [
                {"name": "campus-mcp", "protocolMapper": "oidc-audience-mapper",
                 "config": {"access.token.claim": "true", "included.custom.audience": "campus-mcp"}}
            ]
        }

        def call(path, data=None):
            if data is None:
                return routes[path]
            self.assertEqual("clients/id/protocol-mappers/models", path)
            direct.append(data)

        self.assertEqual(["agent -> campus-governance"], reconcile_clients(call, ["agent"], ["agent"], check=True))
        self.assertFalse(direct)
        for _ in range(2):
            reconcile_clients(call, ["agent"], ["agent"])
        self.assertEqual(1, len(direct))
        self.assertEqual({"included.custom.audience": "campus-governance", "access.token.claim": "true",
                          "id.token.claim": "false"}, direct[0]["config"])
        self.assertEqual([], reconcile_clients(call, ["agent"], ["agent"], check=True))
        direct[0]["config"]["access.token.claim"] = "false"
        with self.assertRaises(ValueError):
            reconcile_clients(call, ["agent"], ["agent"])

    def test_compose_bootstrap_limits_writes_and_verifies(self):
        from unittest.mock import Mock, call, patch
        from post_deploy import bootstrap
        api = Mock()
        with patch("post_deploy.reconcile_roles", return_value=({}, [])) as roles, \
             patch("post_deploy.reconcile_clients", return_value=[]) as clients:
            with self.assertRaises(ValueError):
                bootstrap(api, [], ["agent"], False)
            roles.assert_not_called()
            clients.assert_not_called()
            self.assertEqual(0, bootstrap(api, ["agent"], ["agent"], True))
            roles.assert_called_once_with(api, check=True)
            self.assertTrue(all(c.kwargs.get("check") for c in clients.call_args_list))
            roles.reset_mock()
            clients.reset_mock()
            self.assertEqual(0, bootstrap(api, ["agent"], ["agent"], False))
            self.assertEqual([call(api), call(api, check=True)], roles.call_args_list)
            self.assertEqual([call(api, ["agent"], ["agent"], check=True),
                              call(api, ["agent"], ["agent"]),
                              call(api, ["agent"], ["agent"], check=True)], clients.call_args_list)
            api.assert_not_called()

    def test_registry_credential_is_bound_to_internal_realm(self):
        from unittest.mock import Mock
        from post_deploy import credentials
        path = Mock()
        path.read_text.return_value = ("Registry__Keycloak__Authority=https://sso.aethericforge.ca\n"
                                      "Registry__Keycloak__Realm=int.aethericforge.ca\n"
                                      "Registry__Keycloak__ClientId=forge-campus\n"
                                      "Registry__Keycloak__ClientSecret=synthetic==\n")
        self.assertEqual("synthetic==", credentials(path)["KEYCLOAK_INTERNAL_PROVISIONER_CLIENT_SECRET"])
        path.read_text.return_value = path.read_text.return_value.replace("int.aethericforge.ca", "other")
        with self.assertRaises(ValueError):
            credentials(path)
