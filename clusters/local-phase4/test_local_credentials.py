import getpass
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from configure import ROOT, main
from local_credentials import collect_credentials, destinations, hidden, save_missing
from render import HOSTS, ZONE


class Credentials(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        self.root = home/".config/aetheric-forge/infrastructure"
        self.root.mkdir(parents=True, mode=0o700)
        self.registry = self.root/"profiles.json"
        data = json.loads((ROOT/"docs/profile.example.json").read_text())
        qa = data["profile"]
        host, ip, uid = HOSTS["qa"]
        qa["target"].update(host=host, context="k3d-aetheric-qa", kube_system_uid=uid,
                            kubeconfig=str(home/".kube/config"))
        for name in ("external_dns_tsig","cert_manager_tsig","ldap_bind"):
            qa["secret_files"][name] = str(self.root/name)
        self.data = dict(shared=data["shared"],profiles={"qa":qa})
        self.registry.write_text(json.dumps(self.data))
        self.registry.chmod(0o600)
        self.profile = dict(environment="qa", host=host, lan=ip, uid=uid, context="k3d-aetheric-qa",
                            operator="k8s-qa", key="external-dns-qa-key", challenge_key="cert-manager-qa-key",
                            address="192.168.1.1",port=5335,backend="127.0.0.1:30443",zone=ZONE,
                            public_dns=False,enable=False,dns_secret="external-dns/external-dns-qa-tsig:tsig-secret",
                            issuer_secret="step-ca/step-ca-signer")
        self.local = home/"qa.json"
        self.local.write_text(json.dumps(self.profile))
        self.output = io.StringIO()
        for ctx in (patch.dict(os.environ,HOME=str(home),FORGE_CONFIG_DIR=str(home),
                               ENVIRONMENT="qa",CREDENTIALS_ONLY="yes"),
                    patch("sys.stdin.isatty",return_value=True),patch("sys.stderr.isatty",return_value=True),
                    redirect_stdout(self.output)):
            ctx.__enter__()
            self.addCleanup(ctx.__exit__,None,None,None)

    def test_configure_and_repeat(self):
        inputs = ["dHNpZzE=", "dHNpZzI=", "cn=test,dc=example", " spaces ", " spaces "]
        original = [p.read_bytes() for p in (self.registry, self.local)]
        with patch("getpass.getpass",side_effect=inputs) as read:
            main()
            main()
            self.assertEqual(read.call_count,5)
        self.assertEqual(original,[p.read_bytes() for p in (self.registry,self.local)])
        for value in inputs:
            self.assertNotIn(value,self.output.getvalue())
        refs,_ = destinations(self.profile)
        for p in refs.values():
            self.assertEqual(p.stat().st_mode & 0o777,0o600)
        self.assertEqual(refs["external_dns_tsig"].read_text(),inputs[0])
        self.assertEqual(refs["cert_manager_tsig"].read_text(),inputs[1])
        self.assertEqual(json.loads(refs["ldap_bind"].read_text()),dict(dn=inputs[2],password=inputs[3]))
        with self.assertRaises(FileExistsError):
            save_missing(refs["ldap_bind"],"replacement")

    def test_invalid_or_cancelled(self):
        for values in (["bad!"], ["YQ==","YQ=="],["YQ==","","cn=a","p","q"]):
            with patch("getpass.getpass",side_effect=values), self.assertRaises(ValueError):
                collect_credentials(self.profile)
            self.assertEqual(list(self.root.iterdir()),[self.registry])
        with patch("sys.stdin.isatty", return_value=False), self.assertRaises(ValueError):
            main()
        with patch("getpass.getpass",side_effect=getpass.GetPassWarning), self.assertRaises(ValueError):
            hidden("test")

    def test_separate_paths_and_identity(self):
        with self.assertRaises(ValueError):
            destinations(dict(self.profile,uid="wrong"))
        refs,_ = destinations(self.profile)
        refs["ldap_bind"].symlink_to(self.registry)
        with self.assertRaises(ValueError):
            destinations(self.profile)
        refs["ldap_bind"].unlink()
        self.data["profiles"]["qa"]["secret_files"]["ldap_bind"] = str(refs["external_dns_tsig"])
        self.registry.write_text(json.dumps(self.data))
        with self.assertRaises(ValueError):
            destinations(self.profile)
