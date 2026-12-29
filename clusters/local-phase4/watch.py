"""Read-only local check. Pin approved state explicitly, never learn drift automatically."""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import time

BASE = {"dev":("192.168.1.240","172.21.0.2",32211),
        "qa":("192.168.1.40","172.18.0.3",30898),
        "prod":("192.168.1.40","172.19.0.3",30255)}


def run(*cmd):
    return subprocess.check_output(cmd,text=True,timeout=25,stderr=subprocess.DEVNULL)


def observe(env, wan_file):
    run("bash",str(Path(__file__).with_name("check-access.sh")),env)
    info = run("ifconfig","-a") if platform.system()=="Darwin" else run("ip","-4","addr","show","up")
    lan = sorted(set(re.findall(r"\binet (192\.168\.1\.\d+)\b",info)))
    svc = json.loads(run("kubectl","--context=k3d-aetheric-"+env,"--request-timeout=10s",
                         "-n","kube-system","get","service","traefik","-o","json"))
    lb = sorted(i.get("ip") or i.get("hostname") for i in svc["status"]["loadBalancer"].get("ingress",[]))
    https, = [p["nodePort"] for p in svc["spec"]["ports"] if p["port"]==443]
    result = dict(lan=lan,lb=lb,https=https)
    if wan_file:
        if time.time()-wan_file.stat().st_mtime > 900:
            raise ValueError("stale WAN source")
        ip = ipaddress.ip_address(wan_file.read_text().strip())
        if not ip.is_global:
            raise ValueError("nonpublic WAN source")
        result["wan"] = str(ip)
    return result


def changes(before, now):
    hints = dict(lan="review manual Pi-hole and private A targets after forwarding validation",
                 lb="verify forwarding, never copy a container IP into DNS",
                 https="verify HTTPS forwarding port",wan="review manual public DNS and NAT")
    return [f"{k} {before[k]} -> {now[k]}: {hints[k]}" for k in before if now[k]!=before[k]]


def names(env):
    prefix="" if env=="prod" else env+"-"
    hosts=[prefix+n+".aethericforge.ca" for n in ("www","sso")]
    if env=="prod":
        hosts.extend(["aethericforge.ca","admin.int.aethericforge.ca"])
    return ", ".join(hosts)


def notify(msg):
    print(msg, file=sys.stderr, flush=True)
    tools = [["logger","-t","forge-address",msg]]
    if platform.system()=="Darwin":
        tools.append(["osascript","-e",'on run argv','-e',
                      'display notification (item 1 of argv) with title "Forge address"','-e','end run',msg])
    else:
        tools.append(["notify-send","Forge address",msg])
    for cmd in tools:
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd,timeout=5,stderr=subprocess.DEVNULL)
            except (OSError,subprocess.TimeoutExpired):
                pass


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("env",choices=BASE)
    cli.add_argument("--baseline",type=Path)
    cli.add_argument("--wan-file",type=Path)
    cli.add_argument("--loop",action="store_true")
    args=cli.parse_args()
    os.environ["KUBECONFIG"]=str(Path.home()/".kube/config")
    lan,lb,port=BASE[args.env]
    expected=dict(lan=[lan],lb=[lb],https=port)
    if args.baseline:
        expected=json.loads(args.baseline.read_text())[args.env]
    if set(expected)!=({"lan","lb","https","wan"} if args.wan_file else {"lan","lb","https"}):
        cli.error("baseline and WAN options must agree")
    last=""
    while True:
        try:
            message="; ".join(changes(expected,observe(args.env,args.wan_file)))
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):
            message="check failed, verify login, UID, access, Service and address source"
        if message!=last:
            note = " Keep current PROD overrides on Vulcan until cutover." if args.env=="prod" else ""
            notify(args.env.upper()+" "+(message or "approved address state restored")+" | "+names(args.env)+note)
            last=message
        if not args.loop:
            sys.exit(1 if message else 0)
        time.sleep(300)
