"""Configure local profiles and optionally collect missing credentials."""
import ipaddress
import json
import os
from pathlib import Path
import re
import tempfile

from render import CA, HOSTS, ZONE, build, check, dynamic
from local_paths import paths
from local_credentials import collect_credentials

ROOT = Path(__file__).resolve().parents[2]


def ask(label, default="", pattern=None):
    while True:
        answer = input(label + (f" [{default}]" if default != "" else "") + ": ").strip() or str(default)
        if pattern is None or re.fullmatch(pattern, answer):
            return answer
        print("Invalid selection or format. Supply a reference only.")


def collect(env, prior):
    host, ip, uid = HOSTS[env]
    print(f"{env.upper()} on {host}, context k3d-aetheric-{env}, kube-system {uid}")
    print("Profile fields take references only. Enter secrets only at the separate hidden prompts.")
    print("Private create-only A + TXT in", ZONE, "for", ", ".join(dynamic(env)))
    print("Public DNS disabled. LAN target", ip, "TXT owner", f"aetheric-forge-{env}-private")
    values = dict(environment=env, host=host, uid=uid, lan=ip, context="k3d-aetheric-"+env,
                  public_dns=False, zone=ZONE, issuer_secret="step-ca/step-ca-signer",
                  dns_secret=f"external-dns/external-dns-{env}-tsig:tsig-secret")
    def field(key, label, default="", pattern=None):
        values[key] = ask(label, prior.get(key, default), pattern)
        return values[key]

    ref = r"[A-Za-z0-9_.@:/-]{1,180}"
    field("operator","Local operator login","athena" if env=="dev" else "k8s-"+env,r"[a-z][a-z0-9_-]*")
    field("address","Internal RFC2136 IPv4, verify before approval","192.168.1.1",r"[0-9.]+")
    values["port"] = int(field("port","Update port",5335,r"[0-9]{1,5}"))
    for k,app in (("key","external-dns"),("challenge_key","cert-manager")):
        field(k,app+" TSIG name only"+(" (private DNS-01)" if k=="challenge_key" else ""),
              f"{app}-{env}-key",r"[A-Za-z0-9_.-]+")
    print("Provision the DNS credential at",values["dns_secret"])
    field("challenge_policy","Private DNS-01 scope and challenge view review ID or pending","pending",ref)
    field("acme_email","ACME contact email or pending","pending",r"pending|[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+")
    print("Private challenge Secret", f"cert-manager/cert-manager-{env}-tsig:tsig-secret")
    field("dns_delivery","Credential delivery reference or pending","pending",ref)
    field("dns_policy","Approved zone grants and signed read review ID or pending","pending",ref)
    field("custody","Offline custody process reference or pending","pending",ref)
    field("recovery","Independent backup verification reference or pending","pending",ref)
    field("root","Exported Step CA root certificate path or pending","pending",r"pending|/[a-zA-Z0-9_./-]+\.(pem|crt)")
    values["sha256"] = field("sha256","Verified root SHA-256 hex or pending","pending",
                             r"pending|[a-fA-F0-9]{64}|(?:[a-fA-F0-9]{2}:){31}[a-fA-F0-9]{2}").replace(":","").lower()
    print("Runtime issuer Secret", values["issuer_secret"])
    field("issuer_delivery","Intermediate delivery reference or pending","pending",ref)
    field("backend","Private Traefik HTTPS forward",
          {"dev":"172.21.0.2:32211","qa":"127.0.0.1:30443","prod":"127.0.0.1:31443"}[env],
          r"[0-9.]+:[0-9]{4,5}")
    field("forwarding","Forwarding validation ID or pending","pending",ref)
    field("ldap_bind","LDAP bind Secret reference namespace/name:field or pending","pending",
          r"pending|[a-z0-9.-]+/[a-z0-9.-]+:[a-zA-Z0-9_.-]+")
    if env != "dev":
        field("startup","Hermes persistence and fail-closed test ID or pending","pending",ref)
    values["enable"] = ask("Prepare enabled private writer file after review (yes/no)", "no", "yes|no")=="yes"
    validate(values,env)
    return values


def validate(v,env):
    host,ip,uid = HOSTS[env]
    check((v["environment"],v["host"],v["uid"],v["lan"],v["context"]) ==
          (env,host,uid,ip,"k3d-aetheric-"+env),"target mismatch")
    check(v["public_dns"] is False and v["zone"]==ZONE, "DNS boundary")
    check(v["dns_secret"]==f"external-dns/external-dns-{env}-tsig:tsig-secret" and
          v["issuer_secret"]=="step-ca/step-ca-signer","unexpected secret reference")
    check(v["operator"]==("athena" if env=="dev" else "k8s-"+env),"operator binding mismatch")
    check(ipaddress.IPv4Address(v["address"]) in ipaddress.ip_network("192.168.1.0/24")
          and v["address"].split(".")[-1] not in ("0","255") and 0<v["port"]<65536, "invalid DNS target")
    check(v["key"].lower().rstrip(".")!=v["challenge_key"].lower().rstrip("."),"separate key names required")
    for name in (v["key"],v["challenge_key"]):
        check(re.fullmatch(r"[a-zA-Z0-9_-]+(?:[.][a-zA-Z0-9_-]+)*[.]?",name)
              and not any(e!=env and e in re.split(r"[-._]",name.lower()) for e in HOSTS),"invalid or foreign TSIG")
    addr,port = v["backend"].split(":")
    check((addr=="127.0.0.1" or (env=="dev" and v["backend"]=="172.21.0.2:32211"))
          and re.fullmatch("[1-9][0-9]{3,4}",port) and 1024<=int(port)<=65535,"invalid forwarding endpoint")
    if v["enable"]:
        required=["dns_delivery","dns_policy","custody","recovery","root","sha256","issuer_delivery","forwarding"]
        if env!="dev":
            required.append("startup")
        check(all(v.get(k) and v[k]!="pending" for k in required),"missing approvals, save a preview instead")
        check(re.fullmatch("[0-9a-f]{64}",v["sha256"]),"root fingerprint missing")


def main():
    only = os.environ.get("CREDENTIALS_ONLY") == "yes"
    mode = "local" if only else os.environ.get("CONFIGURE_MODE") or ask("Deployment mode (local/legacy)", "local","local|legacy")
    if mode=="legacy":
        os.execv(str(ROOT/"scripts/configure.sh"),["configure.sh"])
    check(mode=="local","unknown mode")
    env=os.environ.get("ENVIRONMENT") or ask("Environment (dev/qa/prod)","dev","dev|qa|prod")
    check(env in HOSTS,"unknown environment")
    folder=paths()["FORGE_CONFIG_DIR"]
    check(not folder.is_relative_to(ROOT) and folder.is_absolute(),"use an external directory")
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    check(folder.stat().st_uid==os.getuid() and not folder.stat().st_mode & 0o077,"require a private directory")
    path=folder/(env+".json")
    prior=json.loads(path.read_text()) if path.exists() else {}
    if only:
        check(prior, "configure the local profile first")
        validate(prior,env)
        collect_credentials(prior)
        return
    values=collect(env,prior)
    for e in set(HOSTS)-{env}:
        sibling=folder/(e+".json")
        if sibling.exists():
            other=json.loads(sibling.read_text())
            check({values[k].lower().rstrip(".") for k in ("key","challenge_key")}.isdisjoint(
                {other[k].lower().rstrip(".") for k in ("key","challenge_key")}),"TSIG reuse")
            check(values["host"]!=other["host"] or values["backend"]!=other["backend"],"shared Hermes port")
    if prior and ask("Replace existing local profile (yes/no)","no","yes|no")!="yes":
        return
    with tempfile.NamedTemporaryFile(mode="w",dir=folder,delete=False) as f:
        json.dump(values,f,indent=2)
    os.replace(f.name,path)
    print("Saved",path,"(no cluster or DNS changes)")
    if (Path.home()/".config/aetheric-forge/infrastructure/profiles.json").is_file() and \
            ask("Collect missing local TSIG and LDAP credentials (yes/no)", "no", "yes|no") == "yes":
        collect_credentials(values)
    if os.environ.get("PLATFORM_CACHE") and os.environ.get("PHASE4_OUTPUT"):
        build(env,Path(os.environ["PLATFORM_CACHE"]),Path(os.environ["PHASE4_OUTPUT"]),profile=values)


if __name__=="__main__":
    try:
        main()
    except (ValueError,KeyError,EOFError,OSError,KeyboardInterrupt) as exc:
        raise SystemExit(f"Configuration stopped: {exc}") from None
