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
