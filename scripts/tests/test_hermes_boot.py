"""Offline checks for the Hermes boot helper and QA ingress contract."""
import plistlib
import subprocess
import unittest
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parents[2] / "clusters/k3d/hermes-nfs"
HOST = BASE / "host"
BOOT = (HOST / "forge-boot").read_text()


class Boot(unittest.TestCase):
    def test_launch_roles(self):
        subprocess.run(["bash", "-n", str(HOST / "forge-boot")], check=True)
        for role in ("nfs", "qa", "colima"):
            job = plistlib.loads((HOST / (role + ".plist")).read_bytes())
            self.assertEqual(job["ProgramArguments"],
                             ["/bin/bash", "/opt/socket_vmnet/bin/forge-boot", role])
            self.assertEqual(job.get("UserName", "root"), "brian" if role == "colima" else "root")
            self.assertTrue(job["RunAtLoad"])
        self.assertLess(BOOT.index("pin_erwin ||"), BOOT.index("exec /opt/socket_vmnet"))
        self.assertLess(BOOT.index("until erwin_ready"), BOOT.index("exec /opt/socket_vmnet"))

    def test_en7_arp(self):
        # Mock the system calls and root check in memory. Never run the helper as root.
        body = BOOT[BOOT.index("erwin_ready()"):BOOT.index('case "$1" in')]
        for name in ("arp", "route", "ifconfig"):
            body = body.replace(("/usr/sbin/" if name == "arp" else "/sbin/") + name,
                                "mock_" + name)
        body = body.replace("[[ $EUID == 0 ]]", "true")
        mock = """
mock_ifconfig(){ echo 'ether 80:69:1a:17:17:48'; echo 'inet 192.168.1.40 netmask 0xffffff00'; }
mock_route(){ echo "interface: $iface"; }
mock_arp(){
  if [[ $1 == -S ]]; then
    [[ "$*" == "-S 192.168.1.1 88:a2:9e:07:0d:22 ifscope en7" ]] || return 1
    echo setting
    [[ $fail != yes ]] || return 1
    entry="88:a2:9e:7:d:22 on en7 ifscope permanent"
  else
    echo "? (192.168.1.1) at $entry [ethernet]"
  fi
}
"""
        for entry, iface, fail, ok, write in [
            ("88:a2:9e:7:d:22 on en7 ifscope permanent", "en7", "", True, False),
            ("88:a2:9e:07:0d:22 on en7 permanent", "en7", "", True, False),
            ("88:a2:9e:7:d:22 on en7 ifscope", "en7", "", True, True),
            ("34:98:b5:76:ab:6b on en7 ifscope", "en7", "", True, True),
            ("88:a2:9e:7:d:22 on en0 permanent", "en7", "", True, True),
            ("", "en0", "", False, False),
            ("", "en7", "yes", False, True),
        ]:
            with self.subTest(entry=entry, iface=iface, fail=fail):
                result = subprocess.run(["bash", "-c", mock + body + "\npin_erwin"],
                                        env=dict(PATH="/bin:/usr/bin", entry=entry, iface=iface, fail=fail),
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, ok, result.stderr)
                self.assertEqual("setting" in result.stdout, write)

    def test_qa_isolation(self):
        nfs, lan = yaml.safe_load((HOST / "override.yaml").read_text())["networks"]
        for key in ("socket", "interface", "macAddress"):
            self.assertNotEqual(nfs[key], lan[key])
        self.assertEqual(lan["interface"], "qalan0")
        pool, advert = yaml.safe_load_all((BASE / "qa/metallb.yaml").read_text())
        self.assertEqual(pool["spec"]["addresses"], ["192.168.1.230/32"])
        self.assertFalse(pool["spec"]["autoAssign"])
        self.assertEqual(advert["spec"]["interfaces"], [lan["interface"]])
        self.assertEqual(advert["spec"]["ipAddressPools"], [pool["metadata"]["name"]])
        self.assertEqual(advert["spec"]["nodeSelectors"][0]["matchLabels"]["kubernetes.io/hostname"],
                         "k3d-aetheric-qa-server-0")

    def test_tls_path(self):
        route = yaml.safe_load((BASE / "qa/qa-s3-traefik.yaml").read_text())["spec"]
        service = yaml.safe_load((BASE / "qa/s3-service.yaml").read_text())
        self.assertTrue(route["tls"]["passthrough"])
        self.assertEqual(route["routes"][0]["services"], [
            {"name": service["metadata"]["name"], "port": 443}])
        self.assertEqual(service["spec"]["ports"][0]["targetPort"], 8334)
        docs = list(yaml.safe_load_all((BASE / "qa/seaweedfs.yaml").read_text()))
        self.assertFalse(any(d["kind"] in ("Secret", "ClusterRole", "Job") for d in docs))
        deployment = next(d for d in docs if d["kind"] == "Deployment")
        self.assertEqual(deployment["spec"]["strategy"]["type"], "Recreate")
        pod = deployment["spec"]["template"]
        self.assertTrue(service["spec"]["selector"].items() <= pod["metadata"]["labels"].items())
        self.assertFalse(pod["spec"]["automountServiceAccountToken"])
        self.assertIn("-s3.port.https=8334", pod["spec"]["containers"][0]["command"][2])
