"""Plan or reconcile one existing local cluster."""
import sys
import json
import os
import pwd
from pathlib import Path
import subprocess
import tempfile

from configure import ROOT, validate
from local_paths import paths
from reconcile import ORDER, Live, reconcile
from render import HOSTS, build, check

HERE = Path(__file__).resolve().parent


def private(path):
    check(not path.is_symlink() and path.stat().st_uid==os.getuid()
          and not path.stat().st_mode & 0o077, "Require owner-only access to "+str(path))


def main():
    cfg=paths()
    folder=cfg["FORGE_CONFIG_DIR"]
    check(not folder.is_relative_to(ROOT), "Keep profiles outside Git")
    available=[e for e in HOSTS if (folder/(e+".json")).is_file()]
    check(available,"No local profiles found. Run make configure first.")
    private(folder)
    for e in available:
        print(f"  {e}  {HOSTS[e][0]}  k3d-aetheric-{e}")
    env=input("Profile to use (type environment, blank cancels): ").strip()
    if not env:
        return
    check(env in available,"Unknown profile")
    profile=folder/(env+".json")
    private(profile)
    v=json.loads(profile.read_text())
    validate(v,env)
    print(f"{env.upper()} / {v['host']} / {v['context']} / {v['uid']}")
    print("Local login", pwd.getpwuid(os.getuid()).pw_name, "| Profile operator", v["operator"])
    print("Private publication profile", "enabled" if v["enable"] else "disabled",
          "| Public DNS disabled",flush=True)
    mode=sys.argv[1] if len(sys.argv)>1 else "create"
    check(mode in ("plan","create"),"expected plan or create")
    only=os.environ.get("STAGE") or None
    check(only in (None,"render",*ORDER),"Unknown STAGE")
    if mode=="plan":
        check(only is None,"Use make plan universe without STAGE")
        with tempfile.TemporaryDirectory() as tmp:
            destination=Path(tmp)/"plan"
            build(env,cfg["PLATFORM_CACHE"],destination,profile=v)
            reconcile(Live(v,destination),plan=True)
        return
    if only!="render":
        target=env+"/"+(only or "deploy")
        answer=input(f"Enter {target} to proceed (blank cancels): ").strip()
        if not answer:
            return
        check(answer==target,"Confirmation did not match the selected profile")
    output=cfg["PHASE4_RENDER_DIR"]
    check(not output.is_relative_to(ROOT), "Keep rendered files outside Git")
    output.mkdir(mode=0o700,parents=True,exist_ok=True)
    private(output)
    destination=Path(tempfile.mkdtemp(prefix=env+"-",dir=output))/"plan"
    build(env,cfg["PLATFORM_CACHE"],destination,profile=v)
    print("Rendered",destination,flush=True)
    if only!="render":
        reconcile(Live(v,destination),only=only)


if __name__=="__main__":
    try:
        main()
    except (ValueError,KeyError,TypeError,EOFError,OSError,subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Universe stopped: {exc}") from None
