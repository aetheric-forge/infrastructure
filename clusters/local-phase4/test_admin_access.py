"""Run the actual shell guard with local stand-ins for host and Kubernetes calls."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from render import HOSTS

HERE = Path(__file__).resolve().parent
QA = "k3d-aetheric-qa"
PROD = "k3d-aetheric-prod"


class Access(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.config = self.home/".kube/config"
        self.config.parent.mkdir()
        self.config.write_text("fixture")
        self.config.chmod(0o600)
        self.profile = dict(environment="qa",host="hermes",operator="k8s-qa",
                            context=QA,uid=HOSTS["qa"][2],startup="approved")
        self.log = self.home/"calls"
        self.log.touch()
        for name, script in {
            "hostname": 'echo "$MACHINE"',
            "id": 'echo "$LOGIN"',
            "kubectl": r'''
echo "$*" >> "$HOME/calls"
[[ "$KUBECONFIG" == "$HOME/.kube/config" ]] || exit 7
case "$*" in
    'config current-context') echo "$ACTIVE"; exit 0;;
    'config get-contexts -o name') printf '%s\n' "$CONTEXTS"; exit 0;;
esac
[[ "$1" == "--kubeconfig=$KUBECONFIG" && "$2" == "--context=$TARGET" ]] || exit 8
shift 3
case "$*" in
    "config view --minify -o json") echo "$VIEW";;
    *cluster.server*) echo "$API";;
    *proxy-url*) printf '%s' "$TLS";;
    'get namespace kube-system '*) echo "$CLUSTER_UID";;
    'auth whoami '*) echo "$IDENTITY";;
    *) exit 9;;
esac
''',
        }.items():
            path = self.home/name
            path.write_text("#!/bin/bash\nset -eu\n"+script+"\n")
            path.chmod(0o700)
        self.view = {"current-context":QA, "contexts":[dict(name=QA,context=dict(cluster=QA,user="admin@"+QA))],
                     "clusters":[dict(name=QA,cluster={"certificate-authority-data":"DATA+OMITTED"})],
                     "users":[dict(name="admin@"+QA,user={"client-key-data":"DATA+OMITTED",
                                                        "client-certificate-data":"DATA+OMITTED"})]}

    def run_guard(self, target="qa", **changes):
        path = self.home/"qa.json"
        path.write_text(json.dumps(self.profile))
        path.chmod(0o600)
        self.log.write_text("")
        env = dict(os.environ,HOME=str(self.home),FORGE_CONFIG_DIR=str(self.home),
                   PATH=str(self.home)+os.pathsep+os.environ["PATH"],KUBECONFIG="/unexpected",
                   TARGET="k3d-aetheric-"+target,MACHINE="hermes",LOGIN="brian",
                   ACTIVE=QA,CONTEXTS=PROD+"\n"+QA,VIEW=json.dumps(self.view),
                   API="https://0.0.0.0:34939",TLS="",CLUSTER_UID=HOSTS[target][2],IDENTITY="system:admin")
        env.update(changes)
        return subprocess.run(["bash",str(HERE/"check-access.sh"),target],env=env,
                              text=True,capture_output=True)

    def test_admin_qa(self):
        result = self.run_guard()
        self.assertEqual(result.returncode,0,result.stderr)
        calls = self.log.read_text()
        self.assertIn("auth whoami",calls)
        self.assertNotIn("use-context",calls)
        self.assertNotIn(PROD,calls)

    def test_wrong_selection_or_login(self):
        for args in (dict(ACTIVE=PROD),dict(LOGIN="other"),dict(MACHINE="vulcan"),
                     dict(target="prod",ACTIVE=PROD,API="https://0.0.0.0:34940")):
            self.assertNotEqual(self.run_guard(**args).returncode,0)
            self.assertNotIn("get namespace",self.log.read_text())

    def test_cluster_and_identity(self):
        for args in (dict(API="https://0.0.0.0:34940"),dict(TLS="true"),
                     dict(CLUSTER_UID=HOSTS["prod"][2]),dict(IDENTITY="k8s-qa")):
            self.assertNotEqual(self.run_guard(**args).returncode,0)
        self.view["users"][0]["user"]["as"] = "system:admin"
        self.assertNotEqual(self.run_guard().returncode,0)
        self.assertNotIn("get namespace",self.log.read_text())

    def test_approval_and_files(self):
        self.config.chmod(0o644)
        self.assertNotEqual(self.run_guard().returncode,0)
        self.config.chmod(0o600)
        self.profile["startup"]="pending"
        self.assertNotEqual(self.run_guard().returncode,0)
        self.assertNotIn("get namespace",self.log.read_text())

    def test_operators_still_isolated(self):
        self.assertNotEqual(self.run_guard(LOGIN="k8s-qa",IDENTITY="k8s-qa").returncode,0)
        for env, ctx, port in (("qa",QA,34939),("prod",PROD,34940)):
            result=self.run_guard(env,LOGIN="k8s-"+env,IDENTITY="k8s-"+env,CONTEXTS=ctx,
                                  API=f"https://0.0.0.0:{port}")
            self.assertEqual(result.returncode,0,result.stderr)
