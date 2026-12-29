"""Compare the local Phase 4 render to live resources before each stage."""
import json
import os
from pathlib import Path
import subprocess
import yaml

from private_acme import attach
from render import check

HERE = Path(__file__).resolve().parent
ORDER = ("manager", "step", "trust", "issuer", "routes", "dns-preview", "dns-enable")


def contains(actual, desired):
    # Ignore server-generated keys but check every rendered field and list.
    if isinstance(desired, dict):
        return isinstance(actual, dict) and all(
            (key in actual and contains(actual[key], value)) or
            (key not in actual and value in (None, {}, []))
            for key, value in desired.items())
    if isinstance(desired, list):
        return isinstance(actual, list) and len(actual)==len(desired) and all(
            contains(a,b) for a,b in zip(actual,desired))
    return actual == desired


def ready(item):
    status = item.get("status", {})
    if item["kind"] == "Deployment":
        n = item["spec"].get("replicas", 1)
        return (status.get("observedGeneration",0) >= item["metadata"]["generation"]
                and all(status.get(k,0)==n for k in ("updatedReplicas","availableReplicas","replicas")))
    condition = {"Certificate":"Ready", "ClusterIssuer":"Ready",
                 "CustomResourceDefinition":"Established"}.get(item["kind"])
    if condition:
        return any(c["type"]==condition and c["status"]=="True" for c in status.get("conditions",[]))
    return not item["metadata"].get("deletionTimestamp")


def identity(item):
    m=item["metadata"]
    return item["kind"],m.get("namespace"),m["name"]


class Live:
    def __init__(self, profile, directory):
        self.v=profile
        self.env=profile["environment"]
        self.directory=directory
        self.k=["kubectl","--kubeconfig",str(Path.home()/".kube/config"),
                "--context",profile["context"],"--request-timeout=15s"]

    def access(self):
        subprocess.run(["bash",str(HERE/"check-access.sh"),self.env],check=True)

    def get(self,*args, output="json"):
        return subprocess.check_output([*self.k,"get",*args,"--ignore-not-found","-o",output],
                                       text=True).strip()

    def one(self,kind,name,ns=None):
        opts=["-n",ns] if ns else []
        return json.loads(self.get(kind,name,*opts) or "{}")

    def docs(self,name):
        return list(yaml.safe_load_all((self.directory/(name+".yaml")).read_text()))

    def matches(self,name):
        data=json.loads(self.get("-f",str(self.directory/(name+".yaml"))) or "{}")
        live={identity(x):x for x in data.get("items",[data] if data else [])}
        for item in self.docs(name):
            current=live.get(identity(item))
            if not current or not contains(current,item) or not ready(current):
                print("  Missing, changed or not ready:", "/".join(filter(None,identity(item))))
                return False
        return True

    def require(self,*fields):
        missing=[f for f in fields if not self.v.get(f) or self.v[f]=="pending"]
        check(not missing,"complete make configure fields: "+", ".join(missing))

    def secret(self,ns,name):
        return bool(self.get("secret",name,"-n",ns,output="name"))

    def issuer(self):
        self.require("root","sha256","custody","recovery","issuer_delivery")
        return attach(self.directory/"issuer.template.json", self.v["root"], self.v["sha256"])

    def step_inputs(self):
        missing=[]
        pvc=self.one("pvc","step-ca-data","step-ca")
        if pvc.get("status",{}).get("phase")!="Bound":
            missing.append("Bound PVC step-ca/step-ca-data")
        else:
            sc=pvc["spec"].get("storageClassName")
            check(sc and sc!="local-path" and self.one("storageclass",sc).get("provisioner")==
                  "kubernetes.io/no-provisioner", "Step CA requires approved retained storage")
        if not self.one("configmap","step-ca-chain","step-ca"):
            missing.append("ConfigMap step-ca/step-ca-chain")
        if not self.secret("step-ca","step-ca-signer"):
            missing.append("Secret step-ca/step-ca-signer")
        missing.extend(k for k in ("custody","recovery","issuer_delivery")
                       if self.v.get(k,"pending")=="pending")
        check(not missing,"required: "+", ".join(missing))

    def backends(self):
        check(self.one("ingressclass","traefik").get("spec",{}).get("controller")==
              "traefik.io/ingress-controller","Traefik ingress class missing or unexpected")
        missing=[]
        for route in self.docs("routes"):
            if route["kind"]!="IngressRoute":
                continue
            ns=route["metadata"]["namespace"]
            service=route["spec"]["routes"][0]["services"][0]
            name=service["name"]
            ports=self.one("svc",name,ns).get("spec",{}).get("ports",[])
            port=next((p for p in ports if service["port"] in (p.get("name"),p["port"])),None)
            if port:
                slices=json.loads(self.get("endpointslices.discovery.k8s.io","-n",ns,
                                           "-l","kubernetes.io/service-name="+name))
                if any(any((p.get("name") or "")==(port.get("name") or "") for p in s.get("ports",[]))
                       and any(e.get("conditions",{}).get("ready") is True for e in s.get("endpoints",[]))
                       for s in slices["items"]):
                    continue
            missing.append(f"{ns}/{name}:{service['port']}")
        check(not missing,"install or repair application backends: "+", ".join(missing))

    def complete(self,stage):
        if stage=="manager":
            return self.matches("namespaces") and self.matches("manager")
        if stage=="step":
            self.step_inputs()
            return self.matches("step")
        if stage=="trust":
            expected=self.issuer()["spec"]["acme"]["caBundle"]
            for ns in (self.directory/"trust-namespaces").read_text().splitlines():
                if self.get("secret","forge-local-v2-trust","-n",ns,
                            output=r"jsonpath={.data.ca\.crt}")!=expected:
                    return False
            return True
        if stage=="issuer":
            self.require("challenge_policy")
            check(self.secret("cert-manager",f"cert-manager-{self.env}-tsig"),
                  "missing private DNS-01 solver Secret")
            issuer=self.one("clusterissuer","forge-local-v2")
            return contains(issuer,self.issuer()) and ready(issuer) and self.matches("certificates")
        if stage=="routes":
            self.backends()
            return self.matches("routes")
        writer=self.one("deployment","dns-private-external-dns","external-dns")
        active=writer.get("spec",{}).get("replicas",0)>0
        if stage=="dns-preview":
            if active:
                check(self.v["enable"],"active private writer differs from disabled profile; left running")
                check(self.matches("records"),"review record drift before changing an active writer")
                return True
            return self.matches("dns-preview") and self.matches("records")
        check(stage=="dns-enable" and self.v["enable"],"private publication not enabled in profile")
        check(self.secret("external-dns",f"external-dns-{self.env}-tsig"),"missing private TSIG Secret")
        actual=json.loads(self.get("dnsendpoints.externaldns.k8s.io","-n","external-dns"))
        check({identity(x) for x in actual["items"]}=={identity(x) for x in self.docs("records")}
              and self.matches("records"),"review unexpected or changed DNS records")
        return self.matches("dns-enabled")

    def apply(self,stage):
        cmd=["bash",str(HERE/"deploy.sh"),self.env,str(self.directory),stage]
        if stage in ("trust","issuer"):
            cmd.extend([self.v["root"],self.v["sha256"]])
        # The operator already confirmed the named deployment once, after profile selection.
        subprocess.run(cmd,check=True,env={**os.environ,"FORGE_RUN_TARGET":self.env+"/"+stage})


def reconcile(live,plan=False,only=None):
    live.access()
    if live.env!="dev":
        live.require("startup")
    wait=False
    for stage in ORDER:
        if wait:
            print("WAIT ",stage)
            continue
        try:
            done=live.complete(stage)
        except ValueError as exc:
            print("BLOCK",stage,"—",exc)
            if not plan:
                raise SystemExit(1) from exc
            wait=True
            continue
        if done:
            print("SKIP ",stage,"— current and ready",flush=True)
        elif plan:
            print("APPLY",stage)
            wait=True
        else:
            check(not only or only==stage, f"prerequisite {stage} is incomplete")
            print("APPLY",stage,flush=True)
            live.apply(stage)
            check(live.complete(stage),f"{stage} has not converged; inspect status and rerun")
            print("READY",stage,flush=True)
        if stage==only:
            break
