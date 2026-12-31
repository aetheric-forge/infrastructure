"""No VM, Docker, cluster credentials or elevated privileges required."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from step_storage import storage, verify_hermes

spec = importlib.util.spec_from_file_location(
    "prepare_step", Path(__file__).resolve().parents[1] / "k3d/hermes-nfs/step/prepare_step.py")
guest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guest)


class HermesStep(unittest.TestCase):
    def setUp(self):
        self.values = dict(ENVIRONMENT="qa", **storage.contract("qa", storage.SERVER))
        self.rec = storage.hermes_step(self.values)
        self.rec.update(directoryInode=412, state="new", volumeId=str(uuid4()))
        self.rec["approvals"] = dict.fromkeys(self.rec["approvals"], True)

    def test_enrollment(self):
        for state in ("new", "retained"):
            self.rec.update(state=state, retainedEntries=[] if state == "new" else ["MANIFEST"])
            storage.validate(self.values, "step-ca", self.rec, state, hermes=True)
            with self.assertRaises(ValueError):
                storage.validate(self.values, "step-ca", self.rec, state)
            for key, value in dict(uid=1000, primaryGid=11000, node="other",
                                   localPath="/storage", version=1, gid=11003).items():
                with self.subTest(key=key), self.assertRaises(ValueError):
                    storage.validate(self.values, "step-ca", dict(self.rec, **{key: value}),
                                     state, hermes=True)

    def test_environment_specific_source(self):
        for env in ("qa", "prod"):
            rec = storage.hermes_step(dict(ENVIRONMENT=env, **storage.contract(env, storage.SERVER)))
            pv = storage.manifests(rec)[1]["spec"]
            self.assertNotIn("nfs", pv)
            self.assertNotIn("mountOptions", pv)
            self.assertEqual(pv["local"]["path"], "/run/forge-step-" + env)
            term = pv["nodeAffinity"]["required"]["nodeSelectorTerms"][0]
            self.assertEqual(term["matchExpressions"][0]["values"], [f"k3d-aetheric-{env}-server-0"])
            self.assertEqual(pv["persistentVolumeReclaimPolicy"], "Retain")

    def test_guest_credentials_restored_on_failure(self):
        with patch.object(guest, "os") as os, patch.object(storage, "inspect", side_effect=ValueError):
            os.getgroups.return_value = [0]
            with self.assertRaises(ValueError):
                guest.open_source(Path("/mnt"), self.rec)
            self.assertEqual([c.args[0] for c in os.seteuid.call_args_list], [11002, 0])
            self.assertEqual([c.args[0] for c in os.setegid.call_args_list], [11002, 0])
            self.assertEqual([c.args[0] for c in os.setgroups.call_args_list], [[11000], [0]])

    def test_guest_bind_once_and_refuse_drift(self):
        meta = SimpleNamespace(st_ino=412, st_dev=3, st_uid=11002, st_gid=11002, st_mode=0o40700)
        target = Mock()
        target.is_symlink.return_value = False
        target.exists.return_value = False
        target.iterdir.return_value = []
        target.lstat.side_effect = [SimpleNamespace(st_uid=0, st_mode=0o40700), meta, meta]
        with patch.object(guest.os, "fstat", return_value=meta), patch.object(guest, "bind") as bind, \
                patch("os.path.ismount", side_effect=[False, True, True, True, True, True, False]):
            guest.expose(10, target, self.rec, True)
            guest.expose(10, target, self.rec, True)
            target.lstat.side_effect = None
            target.lstat.return_value = SimpleNamespace(st_dev=1, st_ino=412)
            for prepare in (True, False):
                with self.assertRaisesRegex(ValueError, "mismatched"):
                    guest.expose(10, target, self.rec, prepare)
            bind.assert_called_once_with(10, target)

    def test_inspect_real_source_required(self):
        node = self.rec["node"]
        path = self.rec["localPath"]
        live = Mock(env="qa")
        item = dict(metadata=dict(name=node, labels={"kubernetes.io/hostname":node}),
                    status=dict(conditions=[dict(type="Ready", status="True")]))
        live.get.return_value = json.dumps(dict(items=[item]))
        mount = dict(Source=path, Destination=path, Type="bind", RW=True)
        row = f"4 3 0:45 /step-ca {path} rw,nosuid,nodev,noexec - nfs4 {storage.SERVER}:/srv/kubernetes/qa rw"
        child = (f"212 791 0:45 / {path} rw,nosuid,nodev,noexec,relatime shared:348 "
                 f"- nfs4 {storage.SERVER}:/srv/kubernetes/qa/step-ca rw,vers=4.2,hard,proto=tcp")
        results = [json.dumps(self.rec), json.dumps([mount]), row, "412:11002:11002:700"]
        with patch("step_storage.subprocess.check_output") as run:
            run.side_effect = results
            verify_hermes(live, self.rec)
            run.side_effect = results[:2] + [child, results[3]]
            verify_hermes(live, self.rec)
            for index, bad in [(2, child.replace("/qa/step-ca ", "/qa ")),
                               (2, child.replace("/qa/", "/prod/")),
                               (2, child.replace("/step-ca ", "/step-ca-old ")),
                               (2, child.replace(" / ", " /step-ca ")),
                               (2, child.replace(storage.SERVER, "other.invalid")),
                               (2, child.replace("noexec", "exec")),
                               (2, child + "\n" + row),
                               (0, "{}"), (1, "[]"), (2, row.replace("nfs4", "ext4")),
                               (2, row.replace("/qa ", "/prod ")), (3, "999:11002:11002:700")]:
                run.side_effect = results[:index] + [bad]
                with self.assertRaises(ValueError):
                    verify_hermes(live, self.rec)
