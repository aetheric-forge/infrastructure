from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import Mock, patch
from pathlib import Path

from reconcile import Live, ORDER, contains, ready, reconcile


class Sequence(TestCase):
    def setUp(self):
        stream=redirect_stdout(StringIO())
        stream.__enter__()
        self.addCleanup(stream.__exit__,None,None,None)
        self.live=Mock(env="dev")
        self.applied=set()
        self.live.complete.side_effect=lambda s: s in self.applied
        self.live.apply.side_effect=self.applied.add

    def test_deploy_and_repeat(self):
        reconcile(self.live)
        self.assertEqual([c.args[0] for c in self.live.apply.call_args_list],list(ORDER))
        self.live.apply.reset_mock()
        reconcile(self.live)
        self.live.apply.assert_not_called()

    def test_read_only(self):
        reconcile(self.live,plan=True)
        self.live.apply.assert_not_called()
        self.live.complete.side_effect=ValueError("no CA")
        reconcile(self.live,plan=True)
        self.live.apply.assert_not_called()

    def test_block_then_resume(self):
        self.live.complete.side_effect=[False,True,ValueError("no signer")]
        with self.assertRaises(SystemExit):
            reconcile(self.live)
        self.live.apply.assert_called_once_with("manager")
        self.live.complete.side_effect=lambda s:s in self.applied
        reconcile(self.live)
        self.assertEqual([c.args[0] for c in self.live.apply.call_args_list],list(ORDER))

    def test_stage_dependencies(self):
        with self.assertRaises(ValueError):
            reconcile(self.live,only="issuer")
        self.live.apply.assert_not_called()
        self.applied.update(ORDER[:ORDER.index("issuer")])
        reconcile(self.live,only="issuer")
        self.live.apply.assert_called_once_with("issuer")

    def test_failed_convergence_and_wrong_cluster(self):
        self.live.complete.side_effect=lambda s:False
        with self.assertRaises(ValueError):
            reconcile(self.live)
        self.live.apply.assert_called_once_with("manager")
        self.live.access.side_effect=ValueError("wrong UID")
        self.live.apply.reset_mock()
        with self.assertRaises(ValueError):
            reconcile(self.live)
        self.live.apply.assert_not_called()

    def test_writer_and_startup(self):
        live=Live(dict(environment="qa",context="qa",enable=False,startup="pending"),Path("."))
        with patch.object(live,"access"),patch.object(live,"apply") as write:
            with self.assertRaisesRegex(ValueError,"startup"):
                reconcile(live)
            write.assert_not_called()
        with patch.object(live,"one",return_value={"spec":{"replicas":1}}):
            with self.assertRaisesRegex(ValueError,"left running"):
                live.complete("dns-preview")
            live.v["enable"]=True
            with patch.object(live,"matches",return_value=True):
                self.assertTrue(live.complete("dns-preview"))

    def test_readiness_and_drift(self):
        item=dict(kind="Deployment",metadata=dict(generation=2),spec=dict(replicas=1),
                  status=dict(observedGeneration=1,replicas=1,updatedReplicas=1,availableReplicas=1))
        self.assertFalse(ready(item))
        item["status"]["observedGeneration"]=2
        self.assertTrue(ready(item))
        self.assertTrue(contains(item,{"spec":{"replicas":1}}))
        self.assertFalse(contains(item,{"spec":{"replicas":2}}))
