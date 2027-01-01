import base64
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import qa_s3_access as qa


class Inventory(unittest.TestCase):
    @patch.object(qa, "get", return_value="other")
    def test_wrong_cluster(self, get):
        with self.assertRaises(ValueError):
            qa.inventory()
        self.assertEqual(get.call_count, 1)

    @patch.object(qa, "get", side_effect=[qa.UID, "Pending", "a", "b", "c"])
    def test_pending_claim(self, get):
        self.assertFalse(qa.inventory())

    @patch.object(qa, "get")
    def test_formats(self, get):
        for ns, data in [
            ("forge-db", {"access-key-id": "test", "secret-access-key": "dummy"}),
            ("velero", {"cloud": "[default]\naws_access_key_id=test\naws_secret_access_key=dummy"})]:
            get.return_value = json.dumps({"data": {
                k: base64.b64encode(v.encode()).decode() for k, v in data.items()}})
            self.assertEqual(qa.credentials(ns), ("test", "dummy"))

    @patch.object(qa, "credentials", return_value=("duplicate", "test"))
    def test_shared_identity(self, credentials):
        try:
            import boto3
        except ImportError:
            self.skipTest("needs boto3")
        with self.assertRaises(ValueError):
            qa.signed("ca.pem")


class Access(unittest.TestCase):
    def setUp(self):
        try:
            from botocore.exceptions import ClientError
        except ImportError:
            self.skipTest("needs botocore")
        self.error = ClientError
        self.denied = ClientError({"Error": {"Code": "AccessDenied"},
                                   "ResponseMetadata": {"HTTPStatusCode": 403}}, "ListObjectsV2")
        self.clients = {ns: Mock() for ns in qa.PREFIX}
        self.db = self.clients["forge-db"].list_objects_v2
        self.velero = self.clients["velero"].list_objects_v2
        self.db.side_effect = [{}, self.denied]
        self.velero.side_effect = [self.denied, {}]

    def test_isolated(self):
        qa.probe(self.clients)
        for client in (self.db, self.velero):
            self.assertEqual(client.call_count, 2)
            client.assert_called_with(Bucket="velero", Prefix="clusters/qa/", MaxKeys=1)

    def test_excess_grant(self):
        self.db.side_effect = [{}, {}]
        with self.assertRaises(ValueError):
            qa.probe(self.clients)

    def test_own_denied(self):
        self.db.side_effect = self.denied
        with self.assertRaises(self.error):
            qa.probe(self.clients)

    def test_missing_bucket_is_not_denial(self):
        self.db.side_effect = [{}, self.error({"Error": {"Code": "NoSuchBucket"}}, "ListObjectsV2")]
        with self.assertRaises(self.error):
            qa.probe(self.clients)
