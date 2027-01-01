"""Compare the local Phase 4 render to live resources before each stage."""
import json
import os
from pathlib import Path
import subprocess
import yaml

from private_acme import attach
from step_storage import bindings, storage
from step_material import material
from render import check

HERE = Path(__file__).resolve().parent
ORDER = ("manager", "storage-step-ca", "step-material", "step", "trust", "issuer", "routes", "dns-preview", "dns-enable")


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
        # kubectl suppresses even the empty List with --ignore-not-found.
        # Fencing requires a real list response and must propagate API errors.
        inventory = args in (("pv",), ("pvc", "-A"), ("pods", "-A"), ("nodes",))
        optional = [] if inventory else ["--ignore-not-found"]
        return subprocess.check_output([*self.k,"get",*args,*optional,"-o",output],
                                       text=True).strip()

    def one(self,kind,name,ns=None):
        opts=["-n",ns] if ns else []
        return json.loads(self.get(kind,name,*opts) or "{}")

    def docs(self,name):
        return list(yaml.safe_load_all((self.directory/(name+".yaml")).read_text()))

    def inventory(self,name):
        data=json.loads(self.get("-f",str(self.directory/(name+".yaml"))) or "{}")
        return {identity(x):x for x in data.get("items",[data] if data else [])}

    def matches(self,name):
        live=self.inventory(name)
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

    def missing(self, stage):
        if stage == "storage-step-ca":
            return bindings(self, contains)[0]
        docs = material(self) if stage == "step-material" else self.docs("step")
        if stage == "step" and self.env in ("qa", "prod"):
            pods = [obj["spec"]["template"]["spec"] for obj in docs if obj["kind"] == "Deployment"]
            check(len(pods) == 1, "expected one Step deployment")
            security = pods[0].get("securityContext", {})
            gid = storage.GROUP[self.env]
            check(security.get("runAsUser") == security.get("runAsGroup") == gid and
                  security.get("supplementalGroups") == [11000] and "fsGroup" not in security and
                  not pods[0].get("initContainers") and len(pods[0]["containers"]) == 1 and
                  not {"runAsUser", "runAsGroup"}.intersection(pods[0]["containers"][0].get("securityContext", {})),
                  "regenerate Step deployment with the approved Hermes LDAP identity")
        absent = []
        for obj in docs:
            kind, ns, name = identity(obj)
            actual = self.one(kind, name, ns)
            if not actual:
                print("  Missing", kind, name)
                absent.append(obj)
                continue
            check(contains(actual, obj) and not actual["metadata"].get("deletionTimestamp"),
                  f"conflicting {kind}/{name} — review existing resource manually")
            if stage == "step-material":
                check(actual["data"] == obj["data"] and not actual.get("binaryData"),
                      f"unexpected keys in {name} — review custody")
            elif kind == "Deployment":
                pod = actual["spec"]["template"]["spec"]
                check(not pod.get("initContainers") and not pod["securityContext"].get("fsGroup"),
                      "unexpected Step initialization or ownership changes")
        if stage == "step-material" and absent:
            check(not self.one("deployment","step-ca","step-ca"),
                  "review existing Step deployment before restoring missing signer material")
        return absent

    def create_missing(self, stage):
        for obj in self.missing(stage):
            # Atomic create only. Suppress API validation errors that may echo Secret data.
            result = subprocess.run([*self.k,"create","-f","-"], input=json.dumps(obj),
                                    text=True, capture_output=True)
            check(result.returncode == 0, "create failed for " + obj["metadata"]["name"] +
                  " — check RBAC, admission and concurrent changes, then rerun")
        if stage == "storage-step-ca":
            for target in ("pv/forge-"+self.env+"-step-ca","pvc/step-ca-data"):
                subprocess.run([*self.k,"-n","step-ca","wait","--for=jsonpath={.status.phase}=Bound",
                                target,"--timeout=90s"],check=True)
        elif stage == "step":
            subprocess.run([*self.k,"-n","step-ca","rollout","status","deployment/step-ca",
                            "--timeout=180s"],check=True)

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
        if stage=="storage-step-ca":
            return bindings(self, contains)[1]
        if stage=="step-material":
            return not self.missing(stage)
        if stage=="step":
            return not self.missing(stage) and self.matches("step")
        if stage=="trust":
            expected=self.issuer()["spec"]["acme"]["caBundle"]
            for ns in (self.directory/"trust-namespaces").read_text().splitlines():
                if self.get("secret","forge-local-v2-trust","-n",ns,
                            output=r"jsonpath={.data.ca\.crt}")!=expected:
                    return False
            return True
        if stage=="issuer":
            self.require("challenge_policy")
            if self.env == "qa":
                check(self.get("secret","cloudflare-qa-dns01","-n","cert-manager",
                               output="jsonpath={.data.api-token}"),
                      "deliver cert-manager/cloudflare-qa-dns01 key api-token")
            name = f"cert-manager-{self.env}-tsig"
            check(self.get("secret",name,"-n","cert-manager",output="jsonpath={.data.tsig-secret}"),
                  f"deliver cert-manager/{name} key tsig-secret for private DNS-01")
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

    def write(self, obj):
        subprocess.run([*self.k,"apply","--server-side","--field-manager=forge-local-v2","-f","-"],
                       input=json.dumps(obj), text=True, check=True)

    def converge(self, obj, current, *, written=False):
        kind, ns, name = identity(obj)
        if not written and not contains(current, obj):
            self.write(obj)
        elif not written and ready(current):
            return
        target = [kind+"/"+name] + (["-n", ns] if ns else [])
        if kind == "Deployment":
            subprocess.run([*self.k,"rollout","status",*target,"--timeout=180s"],check=True)
        elif kind in ("ClusterIssuer","Certificate","CustomResourceDefinition"):
            condition = "Established" if kind == "CustomResourceDefinition" else "Ready"
            subprocess.run([*self.k,"wait","--for=condition="+condition,*target,"--timeout=240s"],check=True)

    def converge_file(self, name):
        live = self.inventory(name)
        for obj in self.docs(name):
            self.converge(obj, live.get(identity(obj), {}))

    def apply(self,stage):
        self.access()
        if stage == "manager":
            # Install the entire chart before waiting for interdependent deployments.
            pending = []
            for name in ("namespaces", "manager"):
                live = self.inventory(name)
                for obj in self.docs(name):
                    current = live.get(identity(obj), {})
                    changed = not contains(current, obj)
                    if changed:
                        self.write(obj)
                    if name == "manager":
                        pending.append((obj,current,changed))
            for obj,current,changed in pending:
                self.converge(obj,current,written=changed)
            return
        if stage in ("storage-step-ca","step-material","step"):
            if stage != "storage-step-ca":
                check(self.complete("storage-step-ca"), "Step binding no longer ready")
            if stage == "step":
                check(self.complete("step-material"), "Step material no longer ready")
            return self.create_missing(stage)
        if stage == "trust":
            bundle = self.issuer()["spec"]["acme"]["caBundle"]
            for ns in (self.directory/"trust-namespaces").read_text().splitlines():
                name = "forge-local-v2-trust"
                if self.get("secret",name,"-n",ns,output=r"jsonpath={.data.ca\.crt}") != bundle:
                    self.write(dict(apiVersion="v1",kind="Secret",metadata=dict(name=name,namespace=ns),
                                    data={"ca.crt":bundle}))
            return
        if stage == "issuer":
            self.converge(self.issuer(),self.one("clusterissuer","forge-local-v2"))
            self.converge_file("certificates")
            return
        cmd=["bash",str(HERE/"deploy.sh"),self.env,str(self.directory),stage]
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
