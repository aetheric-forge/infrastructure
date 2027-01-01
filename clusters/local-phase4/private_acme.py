"""Private ACME configuration. The offline root key never enters Kubernetes."""
import base64
import hashlib
import json
from pathlib import Path
import ssl
import sys

DIRECTORY = "https://step-ca.step-ca.svc.cluster.local/acme/acme/directory"


def step(names, gid=None, *, ldap=False):
    runtime = gid if ldap else 1000
    config = dict(root="/home/step/certs/root_ca.crt",
                  crt="/home/step/certs/intermediate_ca.crt",
                  key="/run/issuer/intermediate_ca_key",
                  address=":9000", dnsNames=["step-ca.step-ca.svc.cluster.local",
                                            "step-ca.step-ca.svc","127.0.0.1"],
                  db=dict(type="badgerv2",dataSource="/home/step/db"),
                  authority=dict(provisioners=[dict(type="ACME",name="acme",challenges=["dns-01"],
                      claims=dict(defaultTLSCertDuration="720h",maxTLSCertDuration="720h"),
                      policy=dict(x509=dict(allow=dict(dns=sorted(set(names))),
                                            allowWildcardNames=True)))]))
    meta=dict(name="step-ca",namespace="step-ca")
    labels={"app.kubernetes.io/name":"step-ca"}
    volumes=[dict(name="config",configMap={"name":"step-ca-acme"}),
             dict(name="certs",configMap={"name":"step-ca-chain"}),
             dict(name="issuer",secret={"secretName":"step-ca-signer","defaultMode":292,
                 "items":[{"key":k,"path":k} for k in ("intermediate_ca_key","password")]}),
             dict(name="db",persistentVolumeClaim={"claimName":"step-ca-data"})]
    mounts=[dict(name=n,mountPath=p,**({"readOnly":True} if n!="db" else {})) for n,p in
            [("config","/home/step/config"),("certs","/home/step/certs"),
             ("issuer","/run/issuer"),("db","/home/step/db")]]
    pod=dict(automountServiceAccountToken=False,securityContext=dict(runAsNonRoot=True,
             runAsUser=runtime,runAsGroup=runtime,seccompProfile={"type":"RuntimeDefault"}),
             volumes=volumes,containers=[dict(name="step-ca",image="smallstep/step-ca:0.29.0",
             command=["step-ca"],args=["/home/step/config/ca.json","--password-file","/run/issuer/password"],
             securityContext=dict(allowPrivilegeEscalation=False,capabilities={"drop":["ALL"]}),
             ports=[dict(name="https",containerPort=9000)],volumeMounts=mounts,
             readinessProbe=dict(httpGet=dict(path="/health",port=9000,scheme="HTTPS")))])
    # The Step 0.29.0 binary carries cap_net_bind_service=eip. Linux rejects
    # exec when its effective file capability is outside the bounding set.
    if ldap and runtime == 11002:
        pod["containers"][0]["securityContext"]["capabilities"]["add"] = ["NET_BIND_SERVICE"]
    if gid is not None:
        pod["securityContext"]["supplementalGroups"] = [11000 if ldap else gid]
    # The signer is projected into this single-container pod. Never chown a retained PVC.
    return [dict(apiVersion="v1",kind="ConfigMap",metadata=dict(meta,name="step-ca-acme"),
                 data={"ca.json":json.dumps(config,indent=2)}),
            dict(apiVersion="v1",kind="Service",metadata=meta,
                 spec=dict(selector=labels,ports=[dict(name="https",port=443,targetPort=9000)])),
            dict(apiVersion="apps/v1",kind="Deployment",metadata=meta,
                 spec=dict(replicas=1,strategy=dict(type="Recreate"),selector=dict(matchLabels=labels),
                           template=dict(metadata=dict(labels=labels),spec=pod)))]


def issuer(env, key, endpoint, domains):
    solver=dict(selector=dict(dnsNames=sorted(set(domains))),dns01=dict(rfc2136=dict(
        nameserver=endpoint,tsigKeyName=key,tsigAlgorithm="HMACSHA256",
        tsigSecretSecretRef=dict(name=f"cert-manager-{env}-tsig",key="tsig-secret"))))
    return dict(apiVersion="cert-manager.io/v1",kind="ClusterIssuer",
                metadata=dict(name="forge-local-v2"),spec=dict(acme=dict(
                    server=DIRECTORY,privateKeySecretRef=dict(name=f"step-acme-{env}-account"),
                    solvers=[solver])))


def attach(path, root, fingerprint):
    data=json.loads(Path(path).read_text())
    pem=Path(root).read_text().strip()
    if not pem.startswith("-----BEGIN CERTIFICATE-----") or not pem.endswith("-----END CERTIFICATE-----") or pem.count("-----BEGIN")!=1:
        raise ValueError("one public root required")
    der=ssl.PEM_cert_to_DER_cert(pem)
    if hashlib.sha256(der).hexdigest()!=fingerprint or data["spec"]["acme"]["server"]!=DIRECTORY:
        raise ValueError("unverified ACME trust")
    data["spec"]["acme"]["caBundle"]=base64.b64encode((pem+"\n").encode()).decode()
    return data


if __name__=="__main__":
    print(json.dumps(attach(*sys.argv[1:])))


def profiles(out,env,edge_names):
    port=dict(dev=19443,qa=19444,prod=19445)[env]
    (out/"edge-names").write_text("\n".join(edge_names)+"\n")
    for profile,server,plugin in [
            ("private",f"https://127.0.0.1:{port}/acme/acme/directory","rfc2136"),
            ("public","https://acme-v02.api.letsencrypt.org/directory","cloudflare")]:
        label=f"forge-{env}-{profile}"
        (out/f"certbot-{profile}.ini").write_text(
            f"server = {server}\nauthenticator = dns-{plugin}\n"
            f"dns-{plugin}-credentials = /etc/forge/{env}/{profile}-dns.ini\n"
            f"dns-{plugin}-propagation-seconds = 60\n"
            f"config-dir = /etc/letsencrypt/{label}\nwork-dir = /var/lib/letsencrypt/{label}\n"
            f"logs-dir = /var/log/letsencrypt/{label}\n")
