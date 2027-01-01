import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from private_acme import step,profiles,issuer


class ACME(unittest.TestCase):
    def test_authority(self):
        config,service,deploy=step(["dev-www.aethericforge.ca"])
        provisioner=json.loads(config["data"]["ca.json"])["authority"]["provisioners"][0]
        self.assertEqual(provisioner["type"],"ACME")
        self.assertEqual(provisioner["challenges"],["dns-01"])
        self.assertNotIn("root_ca_key",str(deploy))
        self.assertNotIn("root_ca.key",str(deploy))
        self.assertNotIn("initContainers",str(deploy))
        self.assertEqual(service["spec"]["ports"][0]["targetPort"],9000)

    def test_clients(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            for env in ["dev","qa","prod"]:
                profiles(p,env,["test.invalid"])
                (p/"identity.json").write_text(json.dumps({"environment":env}))
                private=(p/"certbot-private.ini").read_text()
                public=(p/"certbot-public.ini").read_text()
                self.assertIn("dns-rfc2136",private)
                self.assertNotIn("cloudflare",private)
                self.assertNotIn("127.0.0.1",public)
                self.assertIn("dns-cloudflare",public)
                cmd=["bash",str(Path(__file__).with_name("certbot-profile.sh")),tmp,"public","issue"]
                result=subprocess.run(cmd,capture_output=True,text=True,env={"PATH":"/usr/bin:/bin"})
                self.assertEqual(result.returncode,2)
                self.assertIn("disabled",result.stdout)
                obj=issuer(env,"challenge-key","192.0.2.1:53",["test.invalid"])
                self.assertEqual(set(obj["spec"]),{"acme"})
                self.assertEqual(obj["spec"]["acme"]["solvers"][0]["selector"]["dnsNames"],["test.invalid"])


class WebAliases(unittest.TestCase):
    def test_web_aliases_and_policy(self):
        from unittest.mock import patch
        import yaml
        from render import build
        with tempfile.TemporaryDirectory() as tmp, patch("render.helm", return_value=[]):
            for env, hosts in {
                "qa": ["qa-www.aethericforge.ca", "qa.aethericforge.ca"],
                "dev": ["dev-www.aethericforge.ca"],
                "prod": ["www.aethericforge.ca", "aethericforge.ca"],
            }.items():
                with self.subTest(env=env):
                    out = Path(tmp)/env
                    build(env, Path(tmp), out)
                    certs = list(yaml.safe_load_all((out/"certificates.yaml").read_text()))
                    web, = [c for c in certs if c["spec"]["secretName"] == "aethericforge-web-tls"]
                    self.assertEqual(web["spec"]["dnsNames"], hosts)
                    routes = yaml.safe_load_all((out/"routes.yaml").read_text())
                    route, = [r for r in routes if r["kind"] == "IngressRoute" and r["metadata"]["name"] == "local-www"]
                    self.assertEqual(route["spec"]["routes"][0]["match"], " || ".join(f"Host(`{h}`)" for h in hosts))
                    config, _, deploy = yaml.safe_load_all((out/"step.yaml").read_text())
                    policy = json.loads(config["data"]["ca.json"])["authority"]["provisioners"][0]["policy"]
                    names = {n for c in certs for n in c["spec"]["dnsNames"]}
                    allowed = set(names)
                    if env == "qa":
                        pending = yaml.safe_load((out/"rabbitmq-pending.yaml").read_text())
                        self.assertEqual(pending["metadata"]["name"], "rabbitmq-server-tls")
                        allowed.update(pending["spec"]["dnsNames"])
                        self.assertEqual(len(certs), 12)
                    self.assertEqual(set(policy["x509"]["allow"]["dns"]), allowed)
                    acme = json.loads((out/"issuer.template.json").read_text())["spec"]["acme"]
                    solvers = acme["solvers"]
                    self.assertEqual(len(solvers), 2 if env == "qa" else 1)
                    web = set()
                    if env == "qa":
                        web = set(hosts + ["qa-sso.aethericforge.ca"])
                        self.assertEqual(set(solvers[1]["selector"]["dnsNames"]), web)
                        self.assertEqual(solvers[1]["dns01"]["cloudflare"]["apiTokenSecretRef"],
                                         {"name":"cloudflare-qa-dns01","key":"api-token"})
                    self.assertEqual(set(solvers[0]["selector"]["dnsNames"]), names - web)
                    self.assertEqual("qa.aethericforge.ca" in names, env == "qa")
                    self.assertNotIn("qa.aethericforge.ca", (out/"records.yaml").read_text())
                    for host in hosts:
                        self.assertIn(host, (out/"edge-names").read_text().splitlines())
                        self.assertIn(f"proxy_ssl_name {host};", (out/"edge.conf").read_text())
                    caps = deploy["spec"]["template"]["spec"]["containers"][0]["securityContext"]["capabilities"]
                    self.assertEqual(caps.get("add", []), ["NET_BIND_SERVICE"] if env == "qa" else [])
                    self.assertEqual(caps["drop"], ["ALL"])
