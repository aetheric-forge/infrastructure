import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import storage
import profiles


def example(env="dev", workload="seaweedfs", state="retained"):
    values = profiles.derive(env, {"dns_host": "dns.invalid", "nfs_host": storage.SERVER,
                                  "ldap_uri": "ldaps://ldap.invalid"},
                             {"target": {"context": env}, "settings": {"public_dns": False,
                                                                        "public_acme": "disabled"}})
    rec = storage.record(values, workload)
    rec.update(uid=rec["uid"] or 101, primaryGid=rec["primaryGid"] or 201,
               state=state, volumeId=str(uuid4()), directoryInode=123,
               retainedEntries=["master", "volume.dat"] if state == "retained" else [],
               approvals=dict.fromkeys(rec["approvals"], True))
    return values, rec


class Contract(unittest.TestCase):
    def test_all_bindings(self):
        paths, names = set(), set()
        for env, group in [("dev",11001), ("qa",11002), ("prod",11003)]:
            for workload in storage.VOLUMES:
                values, rec = example(env, workload)
                storage.validate(values, workload, rec, "retained")
                sc, pv, pvc = storage.manifests(rec)
                spec = pv["spec"]
                self.assertEqual(group,rec["gid"])
                self.assertEqual(sc["provisioner"], "kubernetes.io/no-provisioner")
                self.assertEqual(sc["reclaimPolicy"],"Retain")
                self.assertEqual(spec["persistentVolumeReclaimPolicy"],"Retain")
                self.assertEqual(spec["nfs"]["path"], f"/srv/kubernetes/{env}/{workload}")
                self.assertEqual(spec["claimRef"]["name"],pvc["metadata"]["name"])
                self.assertEqual(spec["claimRef"]["namespace"],pvc["metadata"]["namespace"])
                self.assertEqual(pvc["spec"]["volumeName"],pv["metadata"]["name"])
                self.assertEqual(pvc["spec"]["storageClassName"],sc["metadata"]["name"])
                self.assertIn("hard",spec["mountOptions"])
                self.assertNotIn("soft",spec["mountOptions"])
                self.assertEqual(storage.manifests(rec),[sc,pv,pvc])
                names.add(rec["pv"])
                paths.add(rec["path"])
        self.assertEqual(len(names),30)
        self.assertEqual(len(paths),30)

    def test_unknown_and_conflicting_inputs(self):
        values, rec = example()
        for key, wrong in dict(path="/srv/seaweedfs", export="/srv/storage", gid=11003,
                               uid=0, primaryGid=11002, claim="other", namespace="other",
                               access="ReadWriteMany", pv="other", mode="0777", directoryInode=None,
                               retainedEntries=["../etc"], volumeId="", approvals={}).items():
            with self.subTest(key=key), self.assertRaises(ValueError):
                storage.validate(values, "seaweedfs", {**rec,key:wrong}, "retained")
        for env, workload, state in [("qa","seaweedfs","retained"),("dev","redis","retained"),
                                     ("dev","seaweedfs","new")]:
            with self.assertRaises(ValueError):
                storage.validate(example(env)[0], workload, rec, state)
        with self.assertRaises(ValueError):
            storage.contract("dev","other.invalid")
        with self.assertRaises(ValueError):
            storage.validate(values,"seaweedfs",storage.record(values,"seaweedfs"),"new")

    def test_chart(self):
        for env in storage.GROUP:
            values, rec = example(env)
            aio = storage.seaweed_values(rec)["allInOne"]
            self.assertEqual(aio["replicas"],1)
            self.assertEqual(aio["updateStrategy"]["type"],"Recreate")
            self.assertEqual(aio["data"],dict(type="existingClaim",claimName="seaweedfs-all-in-one-data"))
            self.assertEqual(aio["podSecurityContext"]["supplementalGroups"],[rec["gid"]])
            self.assertEqual(values["VELERO_PREFIX"],"clusters/"+env)
            self.assertEqual(values["S3_ENDPOINT"],f'https://{values["SERVICE_PREFIX"]}s3.int.aethericforge.ca')

    @patch("storage.subprocess.run")
    def test_mount(self, run):
        _, rec = example()
        row = dict(target="/",source=storage.SERVER+":"+rec["export"],fstype="nfs4",
                   options="rw,hard,vers=4.2,proto=tcp,sec=sys,local_lock=none")
        for change in [{}, {"source":storage.SERVER+":/srv/storage"}, {"fstype":"ext4"},
                       {"options":row["options"]+",soft"}, {"options":row["options"]+",noresvport"},
                       {"options":row["options"].replace("4.2","4.1")}]:
            run.return_value.stdout=json.dumps(dict(filesystems=[{**row,**change}]))
            if change:
                with self.assertRaises(ValueError):
                    storage.mount(Path("/"),rec)
            else:
                storage.mount(Path("/"),rec)


class Evidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data = self.root/"seaweedfs"
        self.data.mkdir(mode=0o700)
        self.marker = self.root/".forge-seaweedfs"
        self.values, self.rec = example()
        self.rec["directoryInode"] = self.data.stat().st_ino
        self.mark()
        (self.data/"master").mkdir()
        (self.data/"master"/"state").write_text("sample")
        (self.data/"volume.dat").write_text("sample")
        original = Path.lstat
        def simulated(path):
            real = original(path)
            if path not in (self.root,self.marker,self.data):
                return real
            return SimpleNamespace(st_dev=real.st_dev,st_ino=real.st_ino,st_nlink=real.st_nlink,
                                   st_size=real.st_size,st_uid=101 if path == self.data else 0,
                                   st_gid=11001,st_mode=0o42770 if path == self.root else real.st_mode)
        mock = patch.object(Path,"lstat",simulated)
        mock.start()
        self.addCleanup(mock.stop)

    def mark(self):
        self.marker.write_text(" ".join(self.rec[k] for k in
                               ("filesystem","environment","workload","volumeId","state")))
        self.marker.chmod(0o444)

    def test_missing_or_changed_state(self):
        storage.inspect(self.root,self.rec)
        for key, value in [("volumeId",str(uuid4())),("directoryInode",0),("uid",999),
                           ("state","new"),("gid",11002)]:
            with self.assertRaises(ValueError):
                storage.inspect(self.root,{**self.rec,key:value})
        (self.data/"volume.dat").write_text("")
        with self.assertRaises(ValueError):
            storage.inspect(self.root,self.rec)
        (self.data/"volume.dat").unlink()
        with self.assertRaises(FileNotFoundError):
            storage.inspect(self.root,self.rec)
        (self.data/"volume.dat").symlink_to(self.marker)
        with self.assertRaises(ValueError):
            storage.inspect(self.root,self.rec)

    def test_fresh_only(self):
        self.marker.unlink()
        self.rec.update(state="new",retainedEntries=[])
        self.mark()
        with self.assertRaises(ValueError):
            storage.inspect(self.root,self.rec)
        (self.data/"volume.dat").unlink()
        (self.data/"master"/"state").unlink()
        (self.data/"master").rmdir()
        storage.inspect(self.root,self.rec)

    @patch("profiles.probe")
    @patch("storage.mount")
    def test_output_requires_checks(self, mount, probe):
        args = SimpleNamespace(mount=self.root,context="dev",state="retained",workload="seaweedfs")
        ledger = self.root/"recovery/dev/seaweedfs.json"
        ledger.parent.mkdir(parents=True)
        with self.assertRaises(ValueError):
            profiles.storage_output(args,self.root,self.values,{})
        profiles.write(ledger,self.rec)
        probe.side_effect = ValueError("wrong context")
        with self.assertRaises(ValueError):
            profiles.storage_output(args,self.root,self.values,{})
        self.assertFalse(list(self.root.glob("*/bindings.json")))
        probe.side_effect = None
        with patch("builtins.print"):
            profiles.storage_output(args,self.root,self.values,{})
        self.assertEqual(mount.call_count,2)
        binding, = self.root.glob("*/bindings.json")
        self.assertEqual(json.loads(binding.read_text())["items"],storage.manifests(self.rec))
        self.assertEqual(binding.stat().st_mode & 0o777,0o600)


class StepCA(unittest.TestCase):
    def test_step_patch(self):
        import jsonpatch
        import yaml
        import subprocess
        path = profiles.ROOT / "platform/core/step-ca/base/deployment.yaml"
        for env in storage.GROUP:
            for state in ("new", "retained"):
                values, rec = example(env,"step-ca",state)
                storage.validate(values,"step-ca",rec,state)
                deployment = jsonpatch.apply_patch(yaml.safe_load(path.read_text()),storage.step_patch(rec))
                pod = deployment["spec"]["template"]["spec"]
                self.assertEqual(pod["securityContext"]["runAsUser"],1000)
                self.assertNotIn("fsGroup",pod["securityContext"])
                self.assertEqual(pod["securityContext"]["supplementalGroups"],[rec["gid"]])
                init = pod["initContainers"][0]
                self.assertNotIn("runAsUser",init["securityContext"])
                script = init["command"][-1]
                subprocess.run(["/bin/sh","-n"],input=script,text=True,check=True)
                self.assertNotIn("chown",script)
                self.assertNotIn("chmod",script)
                self.assertEqual("step ca init" in script,state=="new")
                self.assertEqual("test -d db" in script,state=="retained")
