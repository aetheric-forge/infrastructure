"""Render the pinned QA step-issuer chart with a mounted password and limited RBAC."""
import hashlib
from pathlib import Path
import subprocess
import sys
import yaml

chart = Path.home()/".cache/forge/charts/step-issuer-1.12.1.tgz"
if hashlib.sha256(chart.read_bytes()).hexdigest() != "84c8be9fba3a9135983a501a1daff5531b7d8ea706e35c737ddbab14e1069aed":
    raise SystemExit("Unexpected chart digest")
docs = list(yaml.safe_load_all(subprocess.check_output([
    "helm", "template", "step-issuer", str(chart), "-n", "step-issuer",
    "--include-crds", "--set", "serviceAccount.create=true"])))
docs = [obj for obj in docs if obj]
for obj in docs:
    name = obj["metadata"]["name"]
    if obj["kind"] == "ServiceAccount":
        obj["metadata"]["namespace"] = "step-issuer"
    if obj["kind"] == "ClusterRole":
        if name == "step-issuer-manager-role":
            obj["rules"] = [dict(apiGroups=[group], resources=resources, verbs=["get","list","watch"])
                            for group, resources in [
                                ("cert-manager.io", ["certificaterequests"]),
                                ("certmanager.step.sm", ["stepissuers","stepclusterissuers"])]]
        elif name == "step-issuer-approver-role":
            obj["rules"][0]["resourceNames"] = ["stepissuers.certmanager.step.sm/rabbitmq.rabbitmq-step"]
    if obj["kind"] == "Deployment":
        pod = obj["spec"]["template"]["spec"]
        pod["volumes"] = pod.get("volumes") or []
        pod["volumes"].append(dict(name="jwk",secret=dict(secretName="rabbitmq-step-password")))
        manager = next(c for c in pod["containers"] if c["name"] == "manager")
        manager["volumeMounts"] = manager.get("volumeMounts") or []
        manager["volumeMounts"].append(dict(name="jwk",mountPath="/run/jwk",readOnly=True))
    if any("secrets" in rule["resources"] for rule in obj.get("rules", [])):
        raise SystemExit("Unexpected Secret access")
role = dict(apiVersion="rbac.authorization.k8s.io/v1",kind="Role",
            metadata=dict(namespace="rabbitmq",name="step-issuer-status"),
            rules=[dict(apiGroups=[group],resources=[resource],verbs=["get","update","patch"])
                   for group,resource in [("cert-manager.io","certificaterequests/status"),
                                          ("certmanager.step.sm","stepissuers/status")]])
role["rules"].append(dict(apiGroups=[""],resources=["events"],verbs=["create","patch"]))
docs.extend([role,dict(apiVersion=role["apiVersion"],kind="RoleBinding",metadata=role["metadata"].copy(),
                       roleRef=dict(apiGroup="rbac.authorization.k8s.io",kind="Role",name="step-issuer-status"),
                       subjects=[dict(kind="ServiceAccount",namespace="step-issuer",name="step-issuer")])])
yaml.safe_dump_all(docs,sys.stdout)
