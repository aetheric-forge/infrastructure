import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from datetime import datetime, timezone, timedelta
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec
from private_acme import step
from reconcile import Live, identity
from step_material import material
from step_storage import storage, inspect_linux


class Step(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.live = Live(dict(environment="qa",context="qa",uid="uid",custody="approved",
                              recovery="tested",issuer_delivery="approved"), self.path)
        self.live.access = Mock()
        values = dict(ENVIRONMENT="qa", **storage.contract("qa", storage.SERVER))
        self.rec = storage.hermes_step(values)
        self.rec.update(state="new", directoryInode=42, volumeId=str(uuid4()))
        self.rec["approvals"] = dict.fromkeys(self.rec["approvals"], True)
        storage.validate(values, "step-ca", self.rec, "new", hermes=True)
        self.objects = {}
        self.live.one = lambda kind,name,ns=None: self.objects.get(kind,{})
        self.live.get = Mock(return_value='{"items":[]}')
        for mock in (patch("step_storage.enrollment",return_value=self.rec),
                     patch.dict(os.environ,FORGE_CONFIG_DIR=tmp.name)):
            mock.start()
            self.addCleanup(mock.stop)

    def create(self, cmd, **kwargs):
        if "create" in cmd:
            obj = json.loads(kwargs["input"])
            kind = {"StorageClass":"sc","PersistentVolume":"pv","PersistentVolumeClaim":"pvc"}.get(
                obj["kind"],obj["kind"])
            self.assertNotIn(kind,self.objects)
            self.objects[kind] = obj
        return Mock(returncode=0)

    def bind(self):
        with patch("reconcile.subprocess.run",side_effect=self.create):
            self.live.apply("storage-step-ca")
        for kind in ("pv","pvc"):
            self.objects[kind]["status"] = dict(phase="Bound")
        self.objects["pv"]["spec"]["claimRef"]["uid"] = "claim"
        self.objects["pvc"]["metadata"]["uid"] = "claim"
        self.assertTrue(self.live.complete("storage-step-ca"))

    def test_empty_inventory_preserves_list_response(self):
        with patch("reconcile.subprocess.check_output", return_value='{"items":[]}') as call:
            for args in (("pv",), ("pvc", "-A"), ("pods", "-A"), ("nodes",)):
                self.assertEqual(json.loads(Live.get(self.live, *args))["items"], [])
                self.assertNotIn("--ignore-not-found", call.call_args.args[0])
            Live.get(self.live, "pv", "forge-qa-step-ca")
            self.assertIn("--ignore-not-found", call.call_args.args[0])

    def test_fresh_partial_and_retained(self):
        self.objects["sc"] = storage.manifests(self.rec)[0]
        self.bind()
        self.rec.update(state="retained",retainedEntries=["MANIFEST"])
        del self.objects["pvc"]
        with self.assertRaisesRegex(ValueError,"stale"):
            self.live.complete("storage-step-ca")
        del self.objects["pv"]
        self.bind()
        self.objects["pv"]["spec"]["local"]["path"] = "/run/forge-step-prod"
        with self.assertRaisesRegex(ValueError,"conflicting"):
            self.live.apply("storage-step-ca")

    def test_fence(self):
        self.bind()
        pod = dict(metadata=dict(namespace="step-ca"),spec=dict(volumes=[
            dict(persistentVolumeClaim=dict(claimName="step-ca-data"))]))
        self.live.get.side_effect = lambda k,*a: json.dumps(dict(items=[pod] if k=="pods" else []))
        with self.assertRaisesRegex(ValueError,"fence"):
            self.live.complete("storage-step-ca")

    def test_mac(self):
        with patch.dict(os.environ, NFS_MOUNT="/mnt/qa",FORGE_NFS_SSH=""), patch("sys.platform","darwin"):
            with self.assertRaisesRegex(ValueError,"Linux VM"):
                inspect_linux(self.rec)

    def prepare(self):
        directory = self.path/"qa-step"
        directory.mkdir(mode=0o700)
        def save(name, data):
            path = directory/name
            path.write_bytes(data)
            path.chmod(0o600)
            return path
        def ca(name, key, parent=None, signer=None):
            subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME,name)])
            now = datetime.now(timezone.utc)
            return (x509.CertificateBuilder().subject_name(subject)
                    .issuer_name(parent.subject if parent else subject).public_key(key.public_key())
                    .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(days=1))
                    .not_valid_after(now+timedelta(days=1))
                    .add_extension(x509.BasicConstraints(ca=True,path_length=None),critical=True)
                    .sign(signer or key,hashes.SHA256()))
        root = ec.generate_private_key(ec.SECP256R1())
        key = ec.generate_private_key(ec.SECP256R1())
        cert = ca("root",root)
        signer = ca("qa",key,cert,root)
        self.live.v.update(root=str(save("root.pem",cert.public_bytes(ser.Encoding.PEM))),
                           sha256=cert.fingerprint(hashes.SHA256()).hex())
        save("intermediate_ca.crt", signer.public_bytes(ser.Encoding.PEM))
        save("intermediate.sha256",signer.fingerprint(hashes.SHA256()).hex().encode())
        save("password",b"test")
        def encrypted(k):
            return k.private_bytes(ser.Encoding.PEM,ser.PrivateFormat.PKCS8,ser.BestAvailableEncryption(b"test"))
        path = save("intermediate_ca_key",encrypted(key))
        return path,encrypted(root)

    def test_delivery_resume_and_root_rejection(self):
        self.bind()
        path,root = self.prepare()
        chain,secret = material(self.live)
        self.objects["ConfigMap"] = chain
        with patch("reconcile.subprocess.run",side_effect=self.create) as run:
            self.live.apply("step-material")
            self.assertEqual(run.call_count,1)
            self.assertTrue(self.live.complete("step-material"))
            self.assertEqual(self.objects["Secret"],secret)
            self.objects["Secret"]["data"]["password"] = "changed"
            with self.assertRaisesRegex(ValueError,"conflicting"):
                self.live.apply("step-material")
            path.write_bytes(root)
            with self.assertRaisesRegex(ValueError,"verify Step"):
                self.live.apply("step-material")
            path.write_bytes(b"-----BEGIN PRIVATE KEY-----")
            with self.assertRaisesRegex(ValueError,"encrypted"):
                self.live.apply("step-material")
            self.assertEqual(run.call_count,1)

    def test_partial_step_and_repeat(self):
        self.bind()
        self.prepare()
        self.objects.update({obj["kind"]:obj for obj in material(self.live)})
        docs = step(["qa.example.org"],11002,ldap=True)
        self.live.docs = Mock(return_value=docs)
        self.objects["ConfigMap"] = docs[0]
        chain = material(self.live)[0]
        self.live.one = lambda kind,name,ns=None: chain if name=="step-ca-chain" else self.objects.get(kind,{})
        self.live.inventory = lambda name: {identity(x):x for x in self.objects.values()}
        with patch("reconcile.subprocess.run",side_effect=self.create) as run:
            self.live.apply("step")
            deploy = self.objects["Deployment"]
            deploy["metadata"]["generation"] = 1
            deploy["status"] = dict(observedGeneration=1,replicas=1,updatedReplicas=1,availableReplicas=1)
            security = deploy["spec"]["template"]["spec"]["securityContext"]
            self.assertEqual((security["runAsUser"], security["runAsGroup"], security["supplementalGroups"]),
                             (11002, 11002, [11000]))
            self.assertTrue(self.live.complete("step"))
            self.assertEqual(run.call_count,3)

    def test_stale_render(self):
        self.live.docs = Mock(return_value=step(["qa.example.org"], 11002))
        with self.assertRaisesRegex(ValueError, "LDAP identity"):
            self.live.missing("step")

    def test_bind_alias_and_affinity(self):
        self.bind()
        pv = self.objects["pv"]["spec"]
        affinity = pv.pop("nodeAffinity")
        with self.assertRaisesRegex(ValueError, "conflicting"):
            self.live.complete("storage-step-ca")
        pv["nodeAffinity"] = affinity
        other = dict(metadata=dict(name="other"),spec=dict(local=dict(path="/storage/step-ca")))
        self.live.get.side_effect = lambda k,*a: json.dumps(dict(items=[other] if k=="pv" else []))
        with self.assertRaisesRegex(ValueError, "overlapping"):
            self.live.complete("storage-step-ca")

    def test_partial_manager(self):
        ns = dict(apiVersion="v1",kind="Namespace",metadata=dict(name="step-ca"))
        obj = dict(apiVersion="v1",kind="ConfigMap",metadata=dict(name="healthy",namespace="cert-manager"))
        self.live.docs = lambda name: [ns] if name=="namespaces" else [obj]
        self.live.inventory = lambda name: {} if name=="namespaces" else {identity(obj):copy.deepcopy(obj)}
        self.live.write = Mock()
        self.live.apply("manager")
        self.live.write.assert_called_once_with(ns)

    def test_remote_inspection_program(self):
        with patch.dict(os.environ,NFS_MOUNT="/mnt/qa",FORGE_NFS_SSH="linux-qa"), \
                patch("step_storage.subprocess.run",return_value=Mock(returncode=0,stdout="verified")) as run:
            inspect_linux(self.rec)
            program = run.call_args.kwargs["input"]
            compile(program,"inspection","exec")
            self.assertIn("inspect(root, rec)",program)
            self.assertNotIn("step ca init",program)
            run.return_value.stdout = ""
            with self.assertRaisesRegex(ValueError,"inspection failed"):
                inspect_linux(self.rec)

    def test_trust_and_issuer_resume(self):
        (self.path/"trust-namespaces").write_text("step-ca\ncert-manager\n")
        issuer = dict(kind="ClusterIssuer",metadata=dict(name="forge-local-v2"),
                      spec=dict(acme=dict(caBundle="bundle")))
        self.live.issuer = Mock(return_value=issuer)
        self.live.get.side_effect = lambda *a,**kw: "bundle" if a[-1]=="step-ca" else ""
        self.live.write = Mock()
        self.live.apply("trust")
        self.assertEqual(self.live.write.call_count,1)
        self.assertEqual(self.live.write.call_args.args[0]["metadata"]["namespace"],"cert-manager")
        self.live.write.reset_mock()
        self.objects["clusterissuer"] = dict(issuer,status=dict(conditions=[dict(type="Ready",status="True")]))
        self.live.docs = Mock(return_value=[])
        self.live.inventory = Mock(return_value={})
        self.live.apply("issuer")
        self.live.write.assert_not_called()
