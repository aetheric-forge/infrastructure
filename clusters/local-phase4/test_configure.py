import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from configure import ROOT,collect,validate


class LocalProfiles(unittest.TestCase):
    def test_make(self):
        with TemporaryDirectory() as td:
            for env in ("dev","qa","prod"):
                opts=dict(os.environ,CONFIGURE_MODE="local",ENVIRONMENT=env,FORGE_CONFIG_DIR=td,
                          PLATFORM_CACHE="",PHASE4_OUTPUT="")
                def configure():
                    return subprocess.run(["make","configure"],env=opts,cwd=ROOT,text=True,
                                          input="\n"*32,capture_output=True,check=True)
                configure()
                path=Path(td)/(env+".json")
                profile=json.loads(path.read_text())
                self.assertEqual(path.stat().st_mode & 0o777,0o600)
                self.assertFalse(profile["enable"] or profile["public_dns"])
                self.assertEqual(profile["key"],"external-dns-"+env+"-key")
                self.assertNotIn("CloudFlare",configure().stdout)
                self.assertEqual(json.loads(path.read_text()),profile)
                with self.assertRaises(ValueError):
                    validate(dict(profile,enable=True),env)
                with self.assertRaises(ValueError):
                    validate(dict(profile,public_dns=True),env)
