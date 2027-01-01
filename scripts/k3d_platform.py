"""Existing-cluster platform. Render from verified local sources, never from cloud overlays."""
from graphlib import TopologicalSorter
import json
from pathlib import Path
import tempfile

import jsonpatch
import yaml

import storage
from k3d_sources import Inputs, source

NS = "cert-manager external-dns cnpg-system forge-db forge-mongo rabbitmq-system rabbitmq redis keycloak-system step-ca seaweedfs velero argocd".split()
DURABLE = ("step-ca", "seaweedfs", "postgres", "mongo", "mongo-logs", "rabbitmq", "redis")
DNS = "external-dns.alpha.kubernetes.io/hostname"


def obj(kind, name, ns=None, version="v1", **fields):
    meta = {"name": name}
    if ns:
        meta["namespace"] = ns
    return dict(apiVersion=version, kind=kind, metadata=meta, **fields)


def one(path):
    item, = source(path)
    return item


def ingress(item, host):
    spec = item["spec"]
    spec["ingressClassName"] = "nginx-private"
    spec["rules"][0]["host"] = host
    spec["tls"][0]["hosts"] = [host]
    anns = item["metadata"]["annotations"]
    for key in (DNS, "nginx.ingress.kubernetes.io/proxy-ssl-name"):
        if key in anns:
            anns[key] = host
    for key in ("cert-manager.io/cluster-issuer", "argocd.argoproj.io/sync-wave", "metallb.io/address-pool"):
        anns.pop(key, None)
    return item


def runtime(rec):
    result = dict(runAsNonRoot=True, supplementalGroups=[rec["gid"]])
    if rec["uid"] and rec["primaryGid"]:
        result.update(runAsUser=rec["uid"], runAsGroup=rec["primaryGid"])
    return result


def workloads(v, records):
    def private(label):
        return v["SERVICE_PREFIX"] + label + "." + v["INTERNAL_DOMAIN"]
    sc = v["STORAGE_CLASS"]
    step = one("core/step-ca/base/deployment")
    rec = records["step-ca"]
    step = jsonpatch.apply_patch(step, storage.step_patch(rec))
    args = step["spec"]["template"]["spec"]["containers"][0]["args"]
    args[:] = [x for x in args if not x.startswith("--resolver=")]
    redis = one("services/redis/base/statefulset")
    rs = redis["spec"]
    rs.pop("volumeClaimTemplates")
    rs["serviceName"] = "redis-hl"
    pod = rs["template"]["spec"]
    pod["securityContext"] = runtime(records["redis"])
    pod["containers"][0]["readinessProbe"] = dict(periodSeconds=10,timeoutSeconds=5,
        **{"exec":{"command":["sh","-ec",'export REDISCLI_AUTH="$REDIS_PASSWORD"; test "$(redis-cli ping)" = PONG']}})
    pod["volumes"].append(dict(name="data", persistentVolumeClaim={"claimName": records["redis"]["claim"]}))
    redis_service = one("services/redis/overlays/dev/service")
    redis_service["metadata"].pop("annotations")
    redis_service["spec"]["type"] = "ClusterIP"

    if v["ENVIRONMENT"] == "qa":
        db = one("services/forge-db/overlays/qa/cnpg-cluster")
    else:
        db = one("services/forge-db/overlays/dev/cnpg-cluster")
        ds = db["spec"]
        ds.pop("managed")
        ds.update(postgresUID=26, postgresGID=26)
        ds["storage"]["storageClass"] = sc
        ds["backup"]["barmanObjectStore"].update(destinationPath="s3://forge-db/forge-db",
                                                endpointURL=v["S3_ENDPOINT"])
    mongo = one("services/forge-mongo/overlays/dev/mongodb")
    state = mongo["spec"]["statefulSet"]["spec"]
    state["volumeClaimTemplates"] = []
    for key, name in (("mongo", "data-volume"), ("mongo-logs", "logs-volume")):
        state["volumeClaimTemplates"].append(dict(metadata={"name": name}, spec=dict(
            storageClassName=sc, accessModes=["ReadWriteOnce"],
            resources={"requests": {"storage": records[key]["size"]}})))
    state["template"] = {"spec": {"securityContext": runtime(records["mongo"])}}
    rabbit = one("services/rabbitmq/overlays/dev/rabbitmq")
    rabbit["spec"]["persistence"]["storageClassName"] = sc
    rabbit["spec"]["service"] = {"type": "ClusterIP"}
    rabbit["spec"]["override"]["statefulSet"]["spec"]["template"]["spec"]["securityContext"] = runtime(records["rabbitmq"])
    if v["ENVIRONMENT"] == "qa":
        path = "services/forge-keycloak/overlays/qa/"
        keycloak = [one(path + "keycloak"), one(path + "route")]
        keycloak_db = source(path + "database")
    else:
        kc = one("services/forge-keycloak/overlays/dev/keycloak")
        kc["spec"]["db"]["host"] = "forge-db-rw.forge-db.svc.cluster.local"
        kc["spec"]["hostname"]["hostname"] = v["SSO_HOST"]
        keycloak = [kc, ingress(one("services/forge-keycloak/overlays/dev/ingress"), v["SSO_HOST"])]
        keycloak_db = []
    console = source("services/seaweedfs/overlays/prod/console")
    console[0]["data"].update(OAUTH2_PROXY_OIDC_ISSUER_URL=v["KEYCLOAK_ISSUER"],
                              OAUTH2_PROXY_REDIRECT_URL="https://" + private("console") + "/oauth2/callback")
    ingress(console[-1], private("console"))
    return {
        "step-ca": [one("core/step-ca/base/service"), step],
        "redis": [one("services/redis/base/"+x) for x in ("serviceaccount","hl-service","configmap")]
                 + [redis_service,redis],
        "postgres": [db], "mongo": [mongo],
        "rabbitmq": [rabbit,ingress(one("services/rabbitmq/overlays/dev/ingress"),private("rabbitmq"))],
        "keycloak": keycloak, "keycloak-db": keycloak_db,
        "console": console, "argocd": [ingress(one("services/argocd/overlays/dev/ingress"),private("argocd"))],
        "s3-route": [ingress(one("services/seaweedfs/overlays/prod/ingress-s3"),private("s3"))],
        "pg-backup": [] if v["ENVIRONMENT"] == "qa" else [one("services/forge-db/base/forge-db-nightly-backup")],
    }


def controllers(v, inputs, records):
    ops = inputs.operators(qa=v["ENVIRONMENT"] == "qa")
    r = {"mongo-operator": ops["forge-mongo"], "rabbit-operator": ops["rabbitmq"],
         "keycloak-operator": ops["keycloak"],
         "cnpg": inputs.helm("operators/cnpg", version="0.30.0" if v["ENVIRONMENT"] == "qa" else None),
         "metallb": inputs.helm("core/metallb"),
         "cert-manager": inputs.helm("core/cert-manager",dict(crds=dict(enabled=True),extraArgs=[])),
         "ingress": inputs.helm("core/ingress-nginx",dict(controller=dict(
             hostNetwork=False,dnsPolicy="ClusterFirst",ingressClass="nginx-private",
             ingressClassResource=dict(name="nginx-private",default=False),
             service=dict(type="LoadBalancer"))))}
    for scope, provider in [("private","rfc2136"), ("public","cloudflare")]:
        if scope == "public" and not v["PUBLIC_DNS"]:
            continue
        opts = dict(replicaCount=0, policy="create-only", provider=dict(name=provider),
                    sources=["service","ingress"],domainFilters=[v["BASE_DOMAIN"]],
                    txtOwnerId=v[scope.upper()+"_TXT_OWNER"],
                    annotationFilter="aethericforge.ca/"+scope+"-dns=true")
        if scope == "private":
            opts["extraArgs"] = ["--rfc2136-host="+v["INT_DNS_HOST"]]
        r["dns-"+scope] = inputs.helm("core/external-dns", opts,release="dns-"+scope)
    if "dns-public" in r:
        r["dns-public"] = [x for x in r["dns-public"] if x["kind"] != "CustomResourceDefinition"]
    argo = dict(createClusterRoles=False, fullnameOverride="argocd", dex=dict(enabled=False),
                applicationSet=dict(replicas=0),notifications=dict(enabled=False),
                configs=dict(cm={"url": "https://"+v["SERVICE_PREFIX"]+"argocd."+v["INTERNAL_DOMAIN"],
                                 "admin.enabled":"false"},rbac={"policy.default":"role:readonly"}))
    oidc = source("services/argocd/base/kustomization")[0]["helmCharts"][0]["valuesInline"]["configs"]
    conf = yaml.safe_load(oidc["cm"]["oidc.config"])
    conf["issuer"] = v["KEYCLOAK_ISSUER"]
    argo["configs"]["cm"]["oidc.config"] = yaml.safe_dump(conf)
    if v["ENVIRONMENT"] == "qa":
        # Only this dedicated LDAP group receives the Argo CD administrator role.
        argo["configs"]["rbac"].update({
            "scopes": "[groups]",
            "policy.csv": "g, argocd-admins, role:admin\n",
        })
    r["argocd"] = [x for x in inputs.helm("services/argocd",argo,reset=True)
                   if not x["metadata"]["name"].startswith("argocd-applicationset-controller")]
    # Split the OIDC console and bucket enrollment from the storage bootstrap.
    rec = records["seaweedfs"]
    opts = storage.seaweed_values(rec)
    opts["allInOne"]["podSecurityContext"] = dict(enabled=True,**runtime(rec))
    opts["allInOne"]["s3"] = {"createBuckets":[]}
    r["seaweedfs"] = []
    r["console"] = []
    for item in inputs.helm("services/seaweedfs",opts):
        name = item["metadata"]["name"]
        if name == "seaweedfs-sftp-secret" and item["kind"] == "Secret":
            continue  # unused random credentials emitted even when SFTP is disabled
        r["console" if name.startswith("seaweedfs-admin") else "seaweedfs"].append(item)
    r["velero"] = inputs.helm("core/velero",dict(upgradeCRDs=False,deployNodeAgent=False,
        initContainers=[dict(name="velero-plugin-for-aws",image="velero/velero-plugin-for-aws:v1.13.0",
                             volumeMounts=[dict(name="plugins",mountPath="/target")])]))
    bsl = obj("BackupStorageLocation","default","velero","velero.io/v1",spec=dict(
        provider="aws",default=True,accessMode="ReadOnly",credential=dict(name="cloud-credentials",key="cloud"),
        objectStorage=dict(bucket=v["VELERO_BUCKET"],prefix=v["VELERO_PREFIX"]),
        config=dict(region="us-east-1",s3ForcePathStyle="true",s3Url=v["S3_ENDPOINT"])))
    r["velero"].append(bsl)
    r["schedule"] = [obj("Schedule","platform-nightly-backup","velero","velero.io/v1",spec=dict(
        paused=True,schedule="0 4 * * *",template=dict(ttl=str(v["VELERO_TTL_HOURS"])+"h",snapshotVolumes=False,
        defaultVolumesToFsBackup=False,excludedNamespaces=["seaweedfs","velero"],
        excludedResources=["persistentvolumes","persistentvolumeclaims","secrets","pods","jobs.batch"])))]
    return r


def graph(v):
    from k3d_sources import ROOT
    nodes = yaml.safe_load((ROOT / "clusters/k3d/platform.yaml").read_text())
    if not v["PUBLIC_DNS"]:
        del nodes["dns-public"]
    if v["PUBLIC_ACME"] == "disabled":
        nodes["public-tls"]["hold"] = "Trusted external certificates required. No internal fallback."
    nodes["storage-class"] = dict(requires=["namespaces"])
    for name in DURABLE:
        nodes["storage-"+name] = dict(requires=["storage-class"], volume=name)
        if name in ("postgres","mongo","mongo-logs","rabbitmq"):
            nodes["storage-"+name]["hold"] = "Confirm operator reservation, metadata and adoption before precreation"
    if v["ENVIRONMENT"] == "qa":
        nodes["keycloak-operator"]["hold"] = "QA operator and CRDs are already installed. Review upgrades separately."
        nodes["keycloak-db"]["secrets"] = ["forge-db/keycloak-db"]
        nodes["keycloak"]["hold"] = "Verify QA trust bundles, retained database and operator before changes"
        nodes["cnpg"]["hold"] = "Managed by Helm release cnpg in cnpg-system"
        nodes["storage-postgres"]["hold"] = "CNPG owns the PVC and the Hermes bind requires independent verification"
        nodes["postgres"]["secrets"] = ["forge-db/forge-cnpg-superuser"]
    deps = {key: item.get("requires", []) for key,item in nodes.items()}
    order = list(TopologicalSorter(deps).static_order())
    storage.check(set(order) == set(nodes), "unknown platform dependency")
    return {name:nodes[name] for name in order}


def build(v, cache, records):
    nodes = graph(v)
    for name in DURABLE:
        rec = records[name]
        if rec["volumeId"] is not None:
            storage.validate(v,name,rec,rec["state"])
        else:
            storage.check(rec == storage.record(v,name), "invalid unenrolled template")
    if records["mongo"]["uid"] or records["mongo-logs"]["uid"]:
        storage.check(all(records[k]["uid"] == 2000 for k in ("mongo", "mongo-logs")) and
                      records["mongo"]["primaryGid"] == records["mongo-logs"]["primaryGid"],
                      "both Mongo records must match operator identity")
    resources = controllers(v, Inputs(cache), records)
    for name, items in workloads(v, records).items():
        resources.setdefault(name, []).extend(items)
    if v["PRIVATE_LB_IPS"]:
        resources["pool"] = [
            obj("IPAddressPool","private-pool","metallb-system","metallb.io/v1beta1",
                spec=dict(addresses=[ip+"/32" for ip in v["PRIVATE_LB_IPS"]],autoAssign=False)),
            obj("L2Advertisement","forge-private","metallb-system","metallb.io/v1beta1",
                spec=dict(ipAddressPools=["private-pool"]))]
        del nodes["pool"]["hold"]
        for item in resources["ingress"]:
            if item["kind"]=="Service" and item["spec"].get("type")=="LoadBalancer":
                meta = item["metadata"]
                meta["annotations"] = {**(meta.get("annotations") or {}), "metallb.io/address-pool": "private-pool"}
    resources["namespaces"] = [obj("Namespace",ns) for ns in NS]
    for name in DURABLE:
        if v["ENVIRONMENT"] == "qa" and name == "postgres":
            # The operator owns this claim. A generic NFS pair conflicts with the live local PV.
            continue
        sc, pv, pvc = storage.manifests(records[name])
        if not records[name]["volumeId"]:
            pv["metadata"].pop("annotations")
            nodes["storage-"+name]["hold"] = "Unenrolled storage. Preview only. " + nodes["storage-"+name].get("hold","")
        resources["storage-class"] = [sc]
        resources["storage-"+name] = [pv,pvc]
    storage.check(set(resources) <= set(nodes), "unowned resource group")
    seen = set()
    for key, node in nodes.items():
        node["resources"] = resources.get(key,[])
        storage.check(node["resources"] or node.get("hold"), "missing resource definition")
        for x in node["resources"]:
            meta = x["metadata"]
            identity = (x["kind"],meta.get("namespace"),meta["name"])
            storage.check(identity not in seen, "duplicate platform object " + str(identity))
            seen.add(identity)
            storage.check(x["kind"] not in ("Application", "ApplicationSet") and
                          not (x["kind"] == "Secret" and (x.get("data") or x.get("stringData"))),
                          "unexpected secret material or application")
            if x["kind"] == "PersistentVolumeClaim":
                storage.check(key.startswith("storage-"), "implicit claim")
            if x["kind"] == "Ingress":
                hosts = [rule["host"] for rule in x["spec"]["rules"]]
                allowed = [v["SSO_HOST"]] + [v["SERVICE_PREFIX"]+s+"."+v["INTERNAL_DOMAIN"]
                                              for s in ("console","s3","rabbitmq","argocd")]
                storage.check(set(hosts) <= set(allowed) and hosts == x["spec"]["tls"][0]["hosts"],
                              "unapproved hostname")
    return nodes


def run(args, root, v, target):
    import profiles
    import k3d_reconcile as reconcile
    records = {}
    reviewed = {}
    if args.bindings:
        for folder in args.bindings:
            rec = profiles.read(folder/"record.json")
            key = rec["workload"]
            storage.check(key in DURABLE and key not in reviewed, "invalid binding selection")
            storage.check((v["ENVIRONMENT"], key) != ("qa", "postgres"),
                          "QA PostgreSQL uses the Hermes bind and an operator-owned claim")
            storage.validate(v,key,rec,rec["state"])
            expected = dict(apiVersion="v1",kind="List",items=storage.manifests(rec))
            storage.check(profiles.read(folder/"bindings.json") == expected,"altered binding output")
            storage.check(profiles.read(root/v["RECOVERY_DIRECTORY"]/(key+".json")) == rec,
                          "binding does not match current ledger")
            reviewed[key] = rec
    for key in DURABLE:
        records[key] = reviewed.get(key,storage.record(v,key))
    nodes = build(v,args.cache,records)
    if args.operation == "reconcile":
        reconcile.execute(args,root,v,target,nodes,reviewed)
        return
    out = Path(tempfile.mkdtemp(dir=root,prefix=v["ENVIRONMENT"]+"-platform-"))
    # Keep manifests wrapped in the plan. A preview must never be a kubectl apply input.
    profiles.write(out/"platform.json",dict(profile=v, components=nodes,
        deferredClaims=[storage.record(v,k) for k in ("admin","worker","web")],
        prerequisites=dict(secretReferences=sorted(k for k,p in args.refs.items() if p),
                           ldapRealm=v["KEYCLOAK_REALM"],ldapEndpoint=v["LDAP_URI"])))
    print(out)
