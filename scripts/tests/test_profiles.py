import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]


class Profiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.directory = self.root / "store"
        self.env = dict(os.environ, PATH=str(self.root)+":"+os.environ["PATH"],
                        KUBECONFIG="/wrong", ENVIRONMENT="prod", CLOUD="aws")
        self.file = self.root / "private"
        self.file.write_text("never-print-this")
        self.file.chmod(0o600)
        self.data = json.loads((ROOT / "docs/profile.example.json").read_text())
        self.profile = self.data["profile"]
        self.target = self.profile["target"]
        self.target.update(context="dev-cluster", kubeconfig=str(self.file), kube_system_uid=str(uuid4()))
        for key, value in self.profile["secret_files"].items():
            if value:
                self.profile["secret_files"][key] = str(self.file)
        self.env.update(UID_EXPECTED=self.target["kube_system_uid"], API=self.target["server"],
                        CONFIG=str(self.file))
        fake = self.root / "kubectl"
        fake.write_text("""#!/usr/bin/env python3
import json, os, sys
args=sys.argv[1:]
assert args[:5]==['--kubeconfig',os.environ['CONFIG'],'--context','dev-cluster','--request-timeout=10s']
print('never-print-this',file=sys.stderr)
if args[5:]==['config','view','--minify','-o','json']:
    print(json.dumps({'contexts':[{'name':'dev-cluster','context':{'cluster':'selected'}}],
                      'clusters':[{'name':'selected','cluster':{'server':os.environ['API'],
                         'insecure-skip-tls-verify':bool(os.getenv('INSECURE'))}}]}))
else:
    assert args[5:]==['get','namespace','kube-system','-o','jsonpath={.metadata.uid}']
    print(os.environ['UID_EXPECTED'])
""")
        fake.chmod(0o700)

    def command(self, action, *extra, env="dev", context=None, success=True):
        context = context if context is not None else env+"-cluster"
        cmd = [ROOT/"scripts/configure.sh", "--directory", self.directory,
               "--environment", env, "--context", context, action]
        if action == "save":
            source = self.root / (env+".json")
            source.write_text(json.dumps(self.data))
            cmd.extend(["--input", source])
        result = subprocess.run(cmd+list(extra), env=self.env, capture_output=True, text=True)
        self.assertNotIn("never-print-this", result.stdout+result.stderr)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout

    def test_make_and_render(self):
        env = dict(self.env, HOME=str(self.root))
        source = self.root / "input.json"
        source.write_text(json.dumps(self.data))
        def make(action):
            return subprocess.run(["make","-s","profile-"+action,"ENVIRONMENT=dev",
                                   "CONTEXT=dev-cluster","PROFILE="+str(source)],env=env,
                                  cwd=ROOT, text=True,capture_output=True,check=True).stdout.strip()
        make("save")
        make("check")
        first, second = Path(make("render")), Path(make("render"))
        self.assertNotEqual(first, second)
        for directory in (first, second):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            contents = (directory / "derived.json").read_text()
            self.assertNotIn("secret_files",contents)
            self.assertEqual(json.loads(contents),json.loads(make("show")))

    def test_target(self):
        self.command("save")
        self.command("check")
        self.command("check", context="qa-cluster", success=False)
        self.command("check", context="", success=False)
        for key, value in [("API","https://other:443"),("INSECURE","1"),("UID_EXPECTED",str(uuid4()))]:
            old = self.env.copy()
            self.env[key] = value
            self.command("check", success=False)
            self.env = old
        self.file.chmod(0o644)
        self.command("check", success=False)

    def test_collision_and_isolation(self):
        self.command("save")
        self.command("save", env="qa", success=False)
        self.target.update(host="hermes", context="qa-cluster")
        self.command("save", env="qa", success=False)
        for name in ("qa","prod"):
            self.target.update(context=name+"-cluster", kube_system_uid=str(uuid4()))
            self.command("save", env=name)
        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            configs = list(pool.map(lambda e: json.loads(self.command("show",env=e)), ["dev","qa","prod"]))
        self.assertEqual([c["WEB_HOST"] for c in configs],
                         ["dev-www.aethericforge.ca","qa-www.aethericforge.ca","www.aethericforge.ca"])
        self.assertEqual([c["BRANCH"] for c in configs], ["dev","qa","main"])
        self.assertEqual([c["SSO_HOST"] for c in configs],
                         ["dev-sso.aethericforge.ca","qa-sso.aethericforge.ca","sso.aethericforge.ca"])
        for field in ("PRIVATE_TXT_OWNER","PUBLIC_TXT_OWNER","NFS_ROOT"):
            self.assertEqual(len({c[field] for c in configs}),3)
        self.assertEqual((self.directory/"profiles.json").stat().st_mode & 0o777,0o600)

    def test_amendment(self):
        self.command("save")
        before = self.command("show")
        self.command("save", success=False)
        self.data["shared"]["dns_host"] = "new.example.invalid"
        self.command("save","--amend",success=False)
        self.assertEqual(self.command("show"),before)
        self.command("save","--amend","--replace-shared")
        self.assertNotEqual(self.command("show"),before)

    def test_independent_dns_acme(self):
        self.profile["settings"]["public_acme"] = "staging"
        self.command("save",success=False)
        self.profile["secret_files"]["cloudflare_acme"] = str(self.file)
        self.command("save")
        self.assertFalse(json.loads(self.command("show"))["PUBLIC_DNS"])
        self.profile["settings"].update(public_dns=True,public_acme="disabled")
        self.command("save","--amend", success=False)
        self.profile["secret_files"]["cloudflare_dns"] = str(self.file)
        self.command("save","--amend")
        self.assertTrue(json.loads(self.command("show"))["PUBLIC_DNS"])

    def test_invalid(self):
        self.data["shared"]["ldap_uri"] = "ldap://user:never-print-this@host"
        self.command("save",success=False)
        self.data["shared"]["ldap_uri"] = "ldap://erwin.example.invalid"
        self.profile["password"] = "never-print-this"
        self.command("save",success=False)
        del self.profile["password"]
        self.command("save")
        self.assertTrue(json.loads(self.command("show"))["LDAP_STARTTLS"])

    def test_optional_environment_controls(self):
        self.profile["settings"].update(private_lb_ips=["10.12.4.18"],velero_ttl_hours=336)
        self.command("save")
        self.assertEqual(json.loads(self.command("show"))["VELERO_TTL_HOURS"],336)
        self.target.update(host="hermes",context="qa-cluster",kube_system_uid=str(uuid4()))
        self.command("save",env="qa",success=False)
        self.profile["settings"]["private_lb_ips"]=["1.1.1.1"]
        self.command("save",env="qa",success=False)
        self.profile["settings"]["private_lb_ips"]=["10.12.4.19"]
        self.command("save",env="qa")

    @unittest.skipUnless(os.environ.get("PLATFORM_CACHE"),"offline charts required")
    def test_cli_platform(self):
        self.command("save")
        params=["render","--cache",os.environ["PLATFORM_CACHE"]]
        self.command("platform",*params,context="wrong",success=False)
        out=Path(self.command("platform",*params).strip())
        plan=json.loads((out/"platform.json").read_text())
        self.assertEqual(plan["profile"]["WEB_HOST"],"dev-www.aethericforge.ca")
        self.assertEqual(len(plan["deferredClaims"]),3)
        self.assertEqual(len(plan["components"]),38)
        self.assertNotIn(str(self.file),json.dumps(plan))

    def test_legacy_guard(self):
        for provider in ("local","","unknown","aws","civo","gcp"):
            result = subprocess.run(["bash","scripts/lib/cloud-only.sh"],cwd=ROOT,
                                    env=dict(self.env,CLOUD=provider),capture_output=True)
            self.assertEqual(result.returncode == 0, provider in ("aws","civo","gcp"))
