"""Interactive local profile selection. No implicit create, destroy or context change."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from configure import ROOT, validate
from local_paths import paths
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
    print(f"{env.upper()} / {v['host']} / {v['operator']} / {v['context']} / {v['uid']}")
    print("Private writer", "eligible for activation" if v["enable"] else "stopped",
          "| Public DNS disabled")
    choices=["render","manager","step","trust","issuer","routes","dns-preview"]
    if v["enable"]:
        choices.append("dns-enable")
    action=input("Stage ("+", ".join(choices)+", blank cancels): ").strip()
    if not action:
        return
    check(action in choices,"Unavailable stage")
    if action!="render":
        check(env=="dev" or v["startup"]!="pending","Hermes startup approval required")
        subprocess.run(["bash",str(HERE/"check-access.sh"),env],check=True)
        if action in ("trust","issuer","routes","dns-enable"):
            check(all(v[k]!="pending" for k in ("root","sha256","custody","recovery")),
                  "Root and custody references required")
        if action=="step":
            check(all(v[k]!="pending" for k in ("custody","recovery","issuer_delivery")),"Missing Step CA custody")
        if action=="issuer":
            check(v.get("challenge_policy","pending")!="pending","Missing private DNS-01 review")
            check(v["issuer_delivery"]!="pending","Missing issuer delivery")
        if action=="dns-preview":
            count=subprocess.check_output(["kubectl","--kubeconfig",str(Path.home()/".kube/config"),
                  "--context",v["context"],"-n","external-dns","get","deployment",
                  "dns-private-external-dns","--ignore-not-found","-o","jsonpath={.spec.replicas}"],text=True)
            check(count in ("","0"),"Refusing to stop an active DNS writer")
    output=cfg["PHASE4_RENDER_DIR"]
    check(not output.is_relative_to(ROOT), "Keep rendered files outside Git")
    output.mkdir(mode=0o700,parents=True,exist_ok=True)
    private(output)
    destination=Path(tempfile.mkdtemp(prefix=env+"-",dir=output))/"plan"
    build(env,cfg["PLATFORM_CACHE"],destination,profile=v)
    print("Rendered",destination,flush=True)
    if action=="render":
        return
    command=["bash",str(HERE/"deploy.sh"),env,str(destination),action]
    if action in ("trust","issuer"):
        command.extend([v["root"],v["sha256"]])
    subprocess.run(command,check=True)


if __name__=="__main__":
    try:
        main()
    except (ValueError,KeyError,TypeError,EOFError,OSError,subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Universe stopped: {exc}") from None
