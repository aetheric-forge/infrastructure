"""Explicit single-component reconciliation. Never executes during platform render."""
import json
import subprocess

import profiles
import storage

check = storage.check
OWNER = "aethericforge.ca/platform-owner"


def closure(nodes, leaf):
    check(leaf in nodes, "select a platform component")
    required = {leaf}
    for key in reversed(nodes):
        if key in required:
            required.update(nodes[key].get("requires", []))
    return [name for name in nodes if name in required]


def client(target, context, args, payload=None):
    command = ["kubectl","--kubeconfig",target["kubeconfig"],"--context",context,
               "--request-timeout=310s", *args]
    return subprocess.run(command, input=payload, text=True, capture_output=True,
                          check=True, timeout=330).stdout.strip()


def reference(x):
    meta = x["metadata"]
    group = x["apiVersion"].split("/")[0] if "/" in x["apiVersion"] else ""
    kind = x["kind"].lower() + ("."+group if group else "")
    return [kind+"/"+meta["name"]] + (["-n",meta["namespace"]] if meta.get("namespace") else [])


def ready(call, x):
    ref = reference(x)
    kind = x["kind"]
    if kind in ("Deployment","DaemonSet","StatefulSet"):
        call(["rollout","status",*ref,"--timeout=300s"])
        return
    condition = {"CustomResourceDefinition":"condition=Established","Job":"condition=Complete",
                 "PersistentVolumeClaim":"jsonpath={.status.phase}=Bound",
                 "PersistentVolume":"jsonpath={.status.phase}=Bound",
                 "Namespace":"jsonpath={.status.phase}=Active",
                 "Keycloak":"condition=Ready","Cluster":"condition=Ready",
                 "MongoDBCommunity":"jsonpath={.status.phase}=Running",
                 "RabbitmqCluster":"condition=AllReplicasReady",
                 "BackupStorageLocation":"jsonpath={.status.phase}=Available",
                 "Ingress":"jsonpath={.status.loadBalancer.ingress}"}.get(kind)
    if condition:
        call(["wait",*ref,"--for="+condition,"--timeout=300s"])
    else:
        call(["get",*ref,"-o","name"])


def match_storage(x, actual):
    spec, live = x["spec"],actual["spec"]
    keys = ("storageClassName","accessModes","volumeMode")
    if x["kind"] == "PersistentVolume":
        keys += ("mountOptions","persistentVolumeReclaimPolicy","capacity")
        check({"readOnly":False, **live["nfs"]} == spec["nfs"],"NFS endpoint changed")
        check(actual["status"]["phase"] in ("Available","Bound","Pending"),"PV requires manual recovery")
        check(all(live["claimRef"][k] == val for k,val in spec["claimRef"].items()),
              "wrong reservation")
        check(actual["metadata"]["annotations"]["aethericforge.ca/volume-id"] ==
              x["metadata"]["annotations"]["aethericforge.ca/volume-id"],"wrong volume identifier")
    else:
        keys += ("volumeName","resources")
    check(all(spec[key] == live[key] for key in keys),"existing storage differs")


def execute(args, root, v, target, nodes, reviewed):
    check(args.approved_uid == target["kube_system_uid"],"explicit approved cluster UID required")
    required = closure(nodes,args.component)
    for name in required:
        node = nodes[name]
        check(not node.get("hold"), name+" blocked: "+node.get("hold",""))
    profiles.probe(target,args.context)
    call = lambda cmd, payload=None: client(target,args.context,cmd,payload)
    owner = "forge-"+v["ENVIRONMENT"]

    def verify_mount(key):
        check(args.mount and key in reviewed, "reviewed binding and inspection mount required")
        ledger = root/v["RECOVERY_DIRECTORY"]/(key+".json")
        profiles.private(ledger)
        rec = reviewed[key]
        check(profiles.read(ledger) == rec,"stale storage ledger")
        storage.mount(args.mount,rec)
        storage.inspect(args.mount,rec)
        storage.mount(args.mount,rec)

    def existing(x):
        ref = reference(x)
        if x["kind"]=="Secret":
            return bool(call(["get",*ref,"--ignore-not-found","-o","name"]))
        text = call(["get",*ref,"--ignore-not-found","-o","json"])
        if not text:
            return None
        live = json.loads(text)
        check(not live["metadata"].get("deletionTimestamp"),"object terminating")
        if x["kind"]=="Namespace":
            return live
        check(live["metadata"].get("labels",{}).get(OWNER)==owner,"refusing unmanaged object")
        if x["kind"] in ("PersistentVolume","PersistentVolumeClaim"):
            match_storage(x,live)
        if x["kind"]=="StorageClass":
            check(all(live[k]==x[k] for k in ("reclaimPolicy","provisioner","volumeBindingMode")),
                  "wrong storage class")
        return live

    for name in required:
        node = nodes[name]
        volume = node.get("volume")
        if volume:
            verify_mount(volume)
        for value in node.get("secrets",[]):
            ns,secret = value.split("/")
            call(["get","secret/"+secret,"-n",ns,"-o","name"])
        resources = node["resources"]
        # Preflight the entire component before the first write.
        current = [existing(x) for x in resources]
        if volume:
            pv,pvc = current
            if pv and pv["spec"]["claimRef"].get("uid"):
                check(pvc and pv["spec"]["claimRef"]["uid"]==pvc["metadata"]["uid"],
                      "stale reservation requires reviewed rebinding")
            check(not pvc or pv,"claim without PV requires review")
            if not pv:
                for p in json.loads(call(["get","pv","-o","json"]))["items"]:
                    nfs = p["spec"].get("nfs",{})
                    check(nfs.get("path") != reviewed[volume]["path"],"duplicate NFS path")
        if name != args.component:
            check(all(current),"missing dependency: "+name)
        else:
            for x,live in zip(resources,current):
                if live and x["kind"] in ("PersistentVolume","PersistentVolumeClaim","StorageClass",
                                          "Namespace","Secret","Job"):
                    continue
                x["metadata"].setdefault("labels",{})[OWNER]=owner
                if volume:
                    verify_mount(volume)
                profiles.probe(target,args.context)
                call(["apply","--server-side","--field-manager=forge-platform","-f","-"],json.dumps(x))
                if x["kind"]=="CustomResourceDefinition":
                    ready(call,x)
        for x in resources:
            ready(call,x)
    print("Component checks passed:",args.component,"on",v["ENVIRONMENT"])
