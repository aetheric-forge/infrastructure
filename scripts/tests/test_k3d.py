"""Offline. Set PLATFORM_CACHE to run all pinned Helm and Kustomize integrations."""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import k3d_platform as platform
import k3d_reconcile as runner
import profiles
import storage
from test_storage import example

CACHE = os.environ.get("PLATFORM_CACHE")


def fixture(env):
    v, _ = example(env)
    records = {k: example(env,k)[1] for k in platform.DURABLE}
    for key in ("mongo","mongo-logs"):
        records[key]["uid"] = 2000
    return v,records


def resource(nodes,component,kind):
    item, = [x for x in nodes[component]["resources"] if x["kind"]==kind]
    return item


class Platform(unittest.TestCase):
    def test_graph(self):
        for env in storage.GROUP:
            v, _ = fixture(env)
            nodes = platform.graph(v)
            order = list(nodes)
            for name,node in nodes.items():
                for dependency in node.get("requires",[]):
                    self.assertLess(order.index(dependency),order.index(name))
            self.assertIn("seaweedfs",runner.closure(nodes,"velero"))
            self.assertNotIn("institution",runner.closure(nodes,"seaweedfs"))
            self.assertNotIn("velero",runner.closure(nodes,"seaweedfs"))
            self.assertNotIn("ingress",runner.closure(nodes,"redis"))
            self.assertNotIn("dns-public",nodes)
            self.assertIn("hold",nodes["mongo"])
            self.assertIn("hold",nodes["postgres"])
            self.assertIn("hold",nodes["rabbitmq"])
            self.assertIn("hold",nodes["institution"])

    def test_phase4_ownership(self):
        for env in storage.GROUP:
            v, _ = fixture(env)
            nodes = platform.graph(v)
            self.assertNotIn("hold", nodes["storage-step-ca"])
            for component in ("step-ca", "cert-manager", "ingress", "dns-private"):
                self.assertIn("hold", nodes[component])
            for retired in ("ingress-nginx", "metallb-system"):
                self.assertNotIn(retired, platform.NS)

    def test_storage_integration(self):
        for env in storage.GROUP:
            v, records = fixture(env)
            items = platform.workloads(v,records)
            redis = items["redis"][-1]["spec"]
            self.assertNotIn("volumeClaimTemplates",redis)
            pod = redis["template"]["spec"]
            self.assertEqual(pod["securityContext"]["supplementalGroups"],[v["NFS_GID"]])
            self.assertEqual(pod["volumes"][-1]["persistentVolumeClaim"]["claimName"],records["redis"]["claim"])
            mongo = items["mongo"][0]["spec"]["statefulSet"]["spec"]
            for tpl,key in zip(mongo["volumeClaimTemplates"],["mongo","mongo-logs"],strict=True):
                self.assertEqual(tpl["metadata"]["name"]+"-forge-mongo-0",records[key]["claim"])
                self.assertEqual(tpl["spec"]["storageClassName"],v["STORAGE_CLASS"])
            self.assertEqual(items["postgres"][0]["spec"]["storage"]["storageClass"],v["STORAGE_CLASS"])
            self.assertEqual(items["rabbitmq"][0]["spec"]["persistence"]["storageClassName"],v["STORAGE_CLASS"])
            init=items["step-ca"][1]["spec"]["template"]["spec"]["initContainers"][0]
            self.assertNotIn("step ca init",init["command"][-1])
            self.assertNotIn("local-path",json.dumps(items))

    def test_qa_postgres(self):
        v, records = fixture("qa")
        spec = platform.workloads(v, records)["postgres"][0]["spec"]
        self.assertRegex(spec["imageName"], r":17\.12-system-trixie@sha256:[a-f0-9]{64}$")
        self.assertEqual((spec["postgresUID"], spec["postgresGID"]), (26, 102))
        self.assertEqual(records["postgres"]["primaryGid"], spec["postgresGID"])
        self.assertTrue(spec["bootstrap"]["initdb"]["dataChecksums"])
        self.assertEqual(spec["instances"], 1)
        self.assertEqual(spec["storage"]["size"], records["postgres"]["size"])
        template = spec["storage"]["pvcTemplate"]
        self.assertEqual(template["volumeName"], records["postgres"]["pv"])
        self.assertEqual(template["selector"]["matchLabels"], {"forge.qa/workload": "postgres"})
        for key in ("backup", "plugins", "managed"):
            self.assertNotIn(key, spec)

    def test_reject_generic_qa_postgres_binding(self):
        v, records = fixture("qa")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profiles.write(root/"record.json", records["postgres"])
            with self.assertRaisesRegex(storage.StorageError, "Hermes bind"):
                platform.run(SimpleNamespace(bindings=[root]), root, v, {})

    def test_compose_reference(self):
        import hashlib
        for path,digest in COMPOSE.items():
            self.assertEqual(hashlib.sha256((profiles.ROOT/path).read_bytes()).hexdigest(),digest)

    @patch("k3d_reconcile.client")
    @patch("profiles.probe")
    def test_gates_and_repeat_probe(self,probe,client):
        v,_ = fixture("dev")
        t={"kube_system_uid":"trusted"}
        args=SimpleNamespace(component="mongo",approved_uid="wrong",context="ctx")
        with self.assertRaises(ValueError):
            runner.execute(args,None,v,t,platform.graph(v),{})
        args.approved_uid="trusted"
        with self.assertRaises(ValueError):
            runner.execute(args,None,v,t,platform.graph(v),{})
        probe.assert_not_called()
        client.assert_not_called()
        args.component="namespaces"
        nodes={"namespaces":dict(resources=[platform.obj("Namespace",n) for n in ["one","two"]])}
        client.return_value=""
        probe.side_effect=[None,None,ValueError("swapped")]
        with self.assertRaises(ValueError):
            runner.execute(args,None,v,t,nodes,{})
        self.assertEqual(len([c for c in client.call_args_list if c.args[2][0]=="apply"]),1)

    def test_ready_and_no_adoption(self):
        calls=[]
        runner.ready(calls.append,platform.obj("Deployment","test","test","apps/v1"))
        runner.ready(calls.append,platform.obj("PersistentVolumeClaim","claim","test"))
        self.assertEqual(calls[0][:2],["rollout","status"])
        self.assertIn("--for=jsonpath={.status.phase}=Bound",calls[1])
        _,rec=example()
        _,pv,pvc=storage.manifests(rec)
        actual=json.loads(json.dumps(pv))
        actual.update(status={"phase":"Released"})
        with self.assertRaises(ValueError):
            runner.match_storage(pv,actual)
        actual["status"]["phase"]="Bound"
        actual["spec"]["nfs"]["path"]="/srv/seaweedfs"
        with self.assertRaises(ValueError):
            runner.match_storage(pv,actual)


@unittest.skipUnless(CACHE, "PLATFORM_CACHE required for offline chart integration")
class Charts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.outputs={}
        for env in storage.GROUP:
            v,records=fixture(env)
            if env=="qa":
                v["PUBLIC_DNS"]=True
            if env=="prod":
                v["PUBLIC_ACME"]="production"
            cls.outputs[env]=platform.build(v,Path(CACHE),records)

    def test_optional_private_pool_and_replay(self):
        v,records = fixture("dev")
        v.update(PRIVATE_LB_IPS=["10.1.2.3"],VELERO_TTL_HOURS=96)
        nodes = platform.build(v,Path(CACHE),records)
        pool = resource(nodes,"pool","IPAddressPool")
        self.assertEqual(pool["spec"]["addresses"],["10.1.2.3/32"])
        self.assertFalse(pool["spec"]["autoAssign"])
        self.assertEqual(resource(nodes,"schedule","Schedule")["spec"]["template"]["ttl"],"96h")
        self.assertTrue(platform.build(v,Path(CACHE),records)==nodes)

    def test_reviewed_binding_and_tamper(self):
        v, records = fixture("dev")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root/v["RECOVERY_DIRECTORY"]
            ledger.mkdir(parents=True)
            rec = records["redis"]
            profiles.write(ledger/"redis.json", rec)
            profiles.write(root/"record.json", rec)
            payload = dict(apiVersion="v1", kind="List",items=storage.manifests(rec))
            profiles.write(root/"bindings.json",payload)
            args = SimpleNamespace(cache=Path(CACHE), operation="render", bindings=[root],refs={})
            with patch("builtins.print") as output:
                platform.run(args,root,v,{})
            plan = json.loads((output.call_args.args[0]/"platform.json").read_text())
            self.assertNotIn("hold",plan["components"]["storage-redis"])
            self.assertEqual(plan["components"]["storage-redis"]["resources"],payload["items"][1:])
            payload["items"][1]["spec"]["nfs"]["path"]="/srv/storage"
            profiles.write(root/"bindings.json",payload)
            with self.assertRaises(ValueError):
                platform.run(args,root,v,{})

    def test_root_isolation(self):
        for env,nodes in self.outputs.items():
            v,_=fixture(env)
            text=json.dumps(nodes)
            self.assertEqual("dns-public" in nodes,env=="qa")
            for name in ("dns-private","dns-public"):
                if name in nodes:
                    dns=resource(nodes,name,"Deployment")
                    self.assertEqual(dns["spec"]["replicas"],0)
                    self.assertIn("aetheric-forge-"+env+"-"+name.split("-")[1],json.dumps(dns))
            for needle in ["local-path","standard-rwo","blackcircuit.ca","www-dev.","sso-dev.",
                           "/srv/seaweedfs","/srv/storage","minio/","192.168.1.1:5335"]:
                self.assertNotIn(needle,text)
            for other in set(storage.GROUP)-{env}:
                self.assertNotIn("/srv/kubernetes/"+other,text)
            if env == "qa":
                route = resource(nodes, "keycloak", "IngressRouteTCP")["spec"]
                self.assertTrue(route["tls"]["passthrough"])
                self.assertEqual(route["routes"][0]["match"], f"HostSNI(`{v['SSO_HOST']}`)")
                self.assertEqual(route["routes"][0]["services"][0]["port"], 8443)
            else:
                self.assertEqual(resource(nodes,"keycloak","Ingress")["spec"]["rules"][0]["host"],v["SSO_HOST"])
            self.assertEqual(len([x for x in nodes if x.startswith("storage-")]),8)
            for key in platform.DURABLE:
                if env == "qa" and key == "postgres":
                    self.assertIn("hold", nodes["storage-postgres"])
                    self.assertEqual(nodes["storage-postgres"]["resources"], [])
                    continue
                pv,pvc=nodes["storage-"+key]["resources"]
                self.assertEqual(pv["spec"]["persistentVolumeReclaimPolicy"],"Retain")
                self.assertEqual(pvc["spec"]["volumeName"],pv["metadata"]["name"])

    def test_cnpg_qa(self):
        qa = self.outputs["qa"]
        self.assertIn("hold", qa["cnpg"])
        self.assertIn("hold", qa["pg-backup"])
        self.assertEqual(qa["pg-backup"]["resources"], [])
        for env, nodes in self.outputs.items():
            deployment = resource(nodes, "cnpg", "Deployment")
            image = deployment["spec"]["template"]["spec"]["containers"][0]["image"]
            self.assertEqual(image.split(":")[-1], "1.31.0" if env == "qa" else "1.26.0")

    def test_storage_chart_and_backup(self):
        for env,nodes in self.outputs.items():
            v,records=fixture(env)
            dep=resource(nodes,"seaweedfs","Deployment")
            self.assertEqual(dep["spec"]["strategy"]["type"],"Recreate")
            self.assertEqual(dep["spec"]["replicas"],1)
            pod=dep["spec"]["template"]["spec"]
            self.assertEqual(pod["securityContext"]["runAsUser"],records["seaweedfs"]["uid"])
            self.assertIn(records["seaweedfs"]["claim"],json.dumps(pod["volumes"]))
            cmd=pod["containers"][0]["command"][-1]
            for word in ["-dir=/data","-master","-volume","-filer","-s3.iam.readOnly=false"]:
                self.assertIn(word,cmd)
            self.assertNotIn("sftp-secret",json.dumps(nodes["seaweedfs"]))
            bsl=resource(nodes,"velero","BackupStorageLocation")["spec"]
            self.assertEqual(bsl["config"]["s3Url"],v["S3_ENDPOINT"])
            self.assertEqual(bsl["accessMode"],"ReadOnly")
            schedule=resource(nodes,"schedule","Schedule")["spec"]
            self.assertTrue(schedule["paused"])
            self.assertIn("seaweedfs",schedule["template"]["excludedNamespaces"])
            self.assertFalse(schedule["template"]["defaultVolumesToFsBackup"])

    def test_qa_keycloak(self):
        nodes = self.outputs["qa"]
        for key in ("keycloak-operator", "keycloak-db", "keycloak"):
            self.assertIn("hold", nodes[key])
        dep = resource(nodes, "keycloak-operator", "Deployment")
        self.assertTrue(dep["spec"]["template"]["spec"]["containers"][0]["image"].endswith(":26.8.4"))
        role = resource(nodes, "keycloak-db", "DatabaseRole")["spec"]
        db = resource(nodes, "keycloak-db", "Database")["spec"]
        self.assertEqual(role["name"], db["owner"])
        self.assertFalse(any(role[k] for k in ("superuser", "createdb", "createrole")))
        self.assertEqual(db["databaseReclaimPolicy"], "retain")
        kc = resource(nodes, "keycloak", "Keycloak")["spec"]
        self.assertFalse(kc["ingress"]["enabled"])
        self.assertIn("sslmode=verify-full", kc["db"]["url"])
        self.assertEqual(set(kc["truststores"]), {"forge-db", "erwin"})

    def test_qa_ldap_access(self):
        for env, nodes in self.outputs.items():
            maps = {x["metadata"]["name"]: x.get("data", {}) for x in nodes["argocd"]["resources"]
                    if x["kind"] == "ConfigMap"}
            rbac = maps["argocd-rbac-cm"]
            self.assertEqual(rbac["policy.default"], "role:readonly")
            if env != "qa":
                self.assertNotIn("argocd-admins", rbac.get("policy.csv", ""))
                continue
            self.assertEqual(rbac["scopes"], "[groups]")
            self.assertEqual(rbac["policy.csv"].strip(), "g, argocd-admins, role:admin")
            self.assertIn("groups", maps["argocd-cm"]["oidc.config"])
            console = resource(nodes, "console", "ConfigMap")["data"]
            self.assertEqual(console["OAUTH2_PROXY_ALLOWED_GROUPS"], "seaweedfs-admins")
            self.assertEqual(console["OAUTH2_PROXY_REDIRECT_URL"],
                             "https://qa-console.int.aethericforge.ca/oauth2/callback")
            for name in ("institution", "argocd", "console"):
                self.assertIn("hold", nodes[name])

    def test_boundaries(self):
        for nodes in self.outputs.values():
            for x in nodes["argocd"]["resources"]:
                self.assertNotIn(x["kind"],["Application","ApplicationSet","ClusterRole","ClusterRoleBinding"])
            binding=resource(nodes,"keycloak-operator","ClusterRoleBinding")
            self.assertEqual(binding["subjects"][0]["namespace"],"keycloak-system")
            for name in ("cnpg","rabbit-operator","keycloak-operator","mongo-operator","cert-manager"):
                self.assertIn("CustomResourceDefinition",[x["kind"] for x in nodes[name]["resources"]])

    def test_isolated_private_preview(self):
        v,_=fixture("dev")
        args=SimpleNamespace(cache=Path(CACHE),operation="render",bindings=None,refs={"ldap_bind":"sensitive-file-ref"})
        with tempfile.TemporaryDirectory() as root, patch("builtins.print") as output:
            platform.run(args,Path(root),v,{})
            folder=output.call_args.args[0]
            plan=folder/"platform.json"
            self.assertEqual(plan.stat().st_mode&0o777,0o600)
            self.assertNotIn("sensitive-file-ref",plan.read_text())
            self.assertIn("hold",json.loads(plan.read_text())["components"]["storage-redis"])


COMPOSE = {
    "docker/compose.yaml": "56012d6c163fb1270fafd84ea8183e871b2673c493913da42f6a0aaaf72df6ae",
    "docker/keycloak/bootstrap-internal.sh": "81414b46da70e71c82e3a096716529f895a8c3e97e70ed4bc1c8c8515ec2ab86",
    "docker/keycloak/bootstrap.sh": "e5857fabbc0ac19eb75938c13dd180f25c0b88502fae7a9d8dc7d3482219f7e0",
    "docker/nginx/certs/int-aethericforge.cnf": "168ac0e973eee82a4749baeb92efb9ff2dd32879e21e8a385a49baf64a801fe9",
    "docker/nginx/dev-sites.conf": "3db07d3a71d4bbde78e2d37c15de897bd805b34d8d5d18a7a928b2e92ef02d65",
    "docker/postgresql/init/10-databases.sh": "76d32dc7443b2d04bf104b26d249d4a67565dc647571ab0a27c341aa62eab2e2",
    "docker/step-ca/entrypoint.sh": "077900be09d1b87959554b940753e36f657abf1d81a8513fcccefcc00baf6b89",
}
