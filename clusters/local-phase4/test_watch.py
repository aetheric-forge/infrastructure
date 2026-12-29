import unittest
from unittest.mock import patch
import json
import watch


class Alerts(unittest.TestCase):
    def test_drift(self):
        base=dict(lan=["192.168.1.40"],lb=["172.18.0.3"],https=30898,wan="old")
        self.assertEqual(watch.changes(base,base),[])
        for k,v in (("lan",[]),("lb",["172.19.0.3"]),("https",30255),("wan","new")):
            msg, = watch.changes(base,{**base,k:v})
            self.assertTrue(msg.startswith(k+" "))

    def test_both_hosts(self):
        for e, (lan,lb,port) in watch.BASE.items():
            svc={"status":{"loadBalancer":{"ingress":[{"ip":lb}]}},
                 "spec":{"ports":[{"port":443,"nodePort":port}]}}
            with patch("watch.run",side_effect=["",f"inet {lan}/24",json.dumps(svc)]):
                self.assertEqual(watch.observe(e,None),dict(lan=[lan],lb=[lb],https=port))
