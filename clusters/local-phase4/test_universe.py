import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from configure import ROOT
from local_paths import paths


class Universe(unittest.TestCase):
    def test_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            (p/".env").write_text(f'IGNORED=$(touch {p}/bad)\nPHASE4_RENDER_DIR={tmp}/out\n')
            from unittest.mock import patch
            with patch.dict(os.environ,{"HOME":tmp},clear=True):
                self.assertEqual(paths(p)["PHASE4_RENDER_DIR"],p/"out")
            self.assertFalse((p/"bad").exists())

    def test_prompt(self):
        with tempfile.TemporaryDirectory() as td:
            env=dict(os.environ,FORGE_CONFIG_DIR=td,CONFIGURE_MODE="local",PLATFORM_CACHE="",
                     PHASE4_OUTPUT="",PHASE4_RENDER_DIR=td+"/render")
            def call(cmd,stdin):
                return subprocess.run(["make",*cmd.split()],cwd=ROOT,input=stdin,env=env,
                                      text=True,capture_output=True)
            self.assertNotEqual(call("create universe","").returncode,0)
            for e in ("dev","qa","prod"):
                env["ENVIRONMENT"]=e
                self.assertEqual(call("configure","\n"*32).returncode,0)
                result=call("create universe",e+"\n\n")
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertIn("Profile to use",result.stdout)
                self.assertIn("k3d-aetheric-"+e,result.stdout)
            self.assertNotEqual(call("create universe","../dev\n").returncode,0)
            self.assertNotEqual(call("create universe","dev\ndns-enable\n").returncode,0)
            self.assertFalse((Path(td)/"render").exists())
