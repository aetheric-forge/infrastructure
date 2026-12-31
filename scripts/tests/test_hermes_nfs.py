"""Exercise the deployed guest gate without networking or mounts."""
import json
import runpy
import stat
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

BASE = Path(__file__).resolve().parents[2] / "clusters/k3d/hermes-nfs"
GATE = BASE / "guest/usr/local/sbin/forge-nfs"


class HermesStorage(unittest.TestCase):
    def setUp(self):
        self.mac = yaml.safe_load((BASE / "host/override.yaml").read_text())["networks"][0]["macAddress"]
        self.route = dict(dev="nfsbridge0", prefsrc="192.168.1.90")
        self.table = "table inet forge_nfs"
        self.port = 1004
        self.groups = {"qa": 11002, "prod": 11003}
        self.source = "qa"
        self.fs = "nfs4"
        self.mounted = True

    def command(self, args, **kwargs):
        if args[:3] == ("nft", "list", "tables"):
            output = self.table
        elif args[:4] == ("ip", "-j", "route", "get"):
            output = json.dumps([self.route])
        elif args[0] == "findmnt":
            target = args[3]
            env = self.source if target.endswith("/qa") else "prod"
            row = dict(target=target, fstype=self.fs,
                       source="erwin.int.aethericforge.ca:/srv/kubernetes/" + env,
                       options="rw,vers=4.2,hard,proto=tcp,sec=sys,addr=192.168.1.1,"
                               "clientaddr=192.168.1.90,nosuid,nodev,noexec")
            output = json.dumps({"filesystems": [row]})
        elif args[0] == "ss":
            output = f"0 0 192.168.1.90:{self.port} 192.168.1.1:2049"
        else:
            self.fail(args)
        return SimpleNamespace(stdout=output)

    def verify(self):
        def metadata(path):
            return SimpleNamespace(st_mode=stat.S_IFDIR | 0o2770, st_uid=0,
                                   st_gid=self.groups[path.name])

        with patch("sys.argv", [str(GATE), "verify"]), patch("subprocess.run", self.command), \
                patch("os.path.ismount", return_value=self.mounted), \
                patch.object(Path, "exists", return_value=True), \
                patch.object(Path, "read_text", return_value=self.mac), \
                patch.object(Path, "resolve", lambda path: path), patch.object(Path, "lstat", metadata):
            runpy.run_path(str(GATE))

    def test_repeat_verification(self):
        self.verify()
        self.verify()

    def test_refuse_drift(self):
        for field, value, reason in [
            ("mac", "wrong", "interface"),
            ("route", dict(dev="eth0", prefsrc="192.168.1.90"), "route"),
            ("table", "", "firewall"),
            ("mounted", False, "missing mount"),
            ("fs", "virtiofs", "unexpected qa mount"),
            ("source", "prod", "unexpected qa mount"),
            ("groups", {"qa": 11002, "prod": 11002}, "directory identity"),
            ("port", 1024, "reserved-port"),
        ]:
            with self.subTest(field=field), patch.object(self, field, value):
                with self.assertRaisesRegex(SystemExit, reason):
                    self.verify()
