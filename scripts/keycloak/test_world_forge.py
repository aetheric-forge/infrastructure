import unittest
from urllib.error import HTTPError
from urllib.parse import unquote
from unittest.mock import patch
import bootstrap_world_forge as wf


class WorldForgeTests(unittest.TestCase):
    def setUp(self):
        self.agent_mappers = []
        self.roles, self.groups, self.edges = {}, {}, {}
        self.writes, self.mappers, self.members = [], [], []

    def call(self, path, data=None):
        path = unquote(path)
        if data is not None:
            self.writes.append(path)
        if path == "clients?clientId=agent":
            return [dict(id="service", clientId="agent", protocol="openid-connect")]
        if path == "clients/service/default-client-scopes":
            return []
        if path == "clients/service/protocol-mappers/models":
            if data:
                self.agent_mappers.append(data)
            return self.agent_mappers
        if path == "clients?clientId=campus":
            return [dict(id="browser", clientId="campus", protocol="openid-connect")]
        if path == "clients/browser/default-client-scopes":
            return []
        if path == "clients/browser/protocol-mappers/models":
            if data:
                self.mappers.append(data)
            return self.mappers
        if path in ("roles", "groups"):
            name = data["name"]
            if path == "roles":
                self.roles[name] = dict(id=name, name=name)
            else:
                self.groups[name] = []
            return
        category, name, *tail = path.split("/")
        if category == "roles" and name in self.roles:
            if not tail:
                return self.roles[name]
            target = self.edges.setdefault(name, [])
        elif category == "group-by-path" and name in self.groups:
            return dict(path="/" + name, id=name)
        elif category == "groups" and name in self.groups:
            if tail != ["role-mappings", "realm"]:
                return self.members
            target = self.groups[name]
        else:
            raise HTTPError(path, 404, "absent", {}, None)
        if data:
            target.extend(data)
        return target

    def test_check_apply_replay(self):
        self.assertEqual(1, wf.bootstrap(self.call, "campus"))
        self.assertFalse(self.writes)
        self.assertEqual(0, wf.bootstrap(self.call, "campus", True))
        self.assertEqual(set(wf.GROUPS), set(self.groups))
        for name, children in wf.ROLES.items():
            self.assertEqual([self.roles[name]], self.groups[name])
            self.assertEqual(children, [role["name"] for role in self.edges[name]])
        self.assertEqual([wf.MAPPER], self.mappers)
        self.writes.clear()
        self.assertEqual(0, wf.bootstrap(self.call, "campus", True))
        self.assertFalse(self.writes)

    def test_conflict_before_writes(self):
        self.mappers.append(dict(wf.MAPPER, config={"claim.name": "groups", "full.path": "false"}))
        with self.assertRaises(ValueError):
            wf.bootstrap(self.call, "campus", True)
        self.mappers.clear()
        self.groups["world-gm"] = []
        self.members.append({"id": "existing"})
        with self.assertRaises(ValueError):
            wf.bootstrap(self.call, "campus", True)
        self.assertFalse(self.writes)

    def test_provisioner_credential_and_default_read_only(self):
        with patch.dict("os.environ", {wf.SECRET: "synthetic"}), patch.object(wf, "admin_api", return_value=self.call) as api, \
             patch("sys.argv", ["bootstrap_world_forge.py", "--browser-client", "campus"]):
            self.assertEqual(1, wf.main())
            self.assertEqual("provisioner", api.call_args.args[0]["PROVISIONER_CLIENT"])
            self.assertFalse(self.writes)

    def test_campaign_roles_are_independent_without_visitor(self):
        wf.bootstrap(self.call, "campus", True)
        for name, permission in [("world-gm", "gm"), ("world-player", "play")]:
            self.assertEqual([self.roles[name]], self.groups[name])
            self.assertEqual({"campus:world:campaign:" + permission},
                             {r["name"] for r in self.edges[name]})
        self.assertFalse(set(wf.RETIRED).intersection(self.roles))
        self.assertFalse(set(wf.RETIRED).intersection(self.groups))
        self.assertFalse(self.agent_mappers)

    def test_module_audience_is_explicit_and_idempotent(self):
        clients = ["agent", "agent"]
        self.assertEqual(1, wf.bootstrap(self.call, "campus", query_clients=clients))
        self.assertFalse(self.writes)
        self.assertEqual(0, wf.bootstrap(self.call, "campus", True, query_clients=clients))
        self.assertEqual(1, len(self.agent_mappers))
        self.assertEqual("campus-institutions", self.agent_mappers[0]["config"]["included.custom.audience"])
        self.assertEqual([wf.MAPPER], self.mappers)
        self.writes.clear()
        self.assertEqual(0, wf.bootstrap(self.call, "campus", True, query_clients=clients))
        self.assertFalse(self.writes)

    def test_wrong_query_client_stops_before_writes(self):
        with self.assertRaises(ValueError):
            wf.bootstrap(self.call, "campus", True, query_clients=["campus"])
        self.assertFalse(self.writes)

    def test_retirement_check_is_read_only(self):
        self.assertEqual(0, wf.check_retirement(self.call))
        self.roles["campus:world:read"] = dict(id="old")
        self.assertEqual(1, wf.check_retirement(self.call))
        self.assertFalse(self.writes)
        with self.assertRaises(HTTPError):
            wf.check_retirement(self.forbidden)

    def forbidden(self, path):
        raise HTTPError(path, 403, "forbidden", {}, None)
