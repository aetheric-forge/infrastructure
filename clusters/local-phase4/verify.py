"""Run with python3 verify.py CHART_DIRECTORY /absolute/path/to/nginx."""
from pathlib import Path
import copy
import private_acme, ssl, hashlib
import subprocess
import sys
import tempfile
import yaml
import jsonschema

from render import build, HOSTS, APPS, dynamic, fqdn, CA, check
from origins import transform


def read(path):
    return list(yaml.safe_load_all(path.read_text()))


def validate_crs(resources, docs):
    crds = {c["spec"]["names"]["kind"]:c for c in resources
            if c["kind"]=="CustomResourceDefinition"}
    for doc in docs:
        ver = doc["apiVersion"].split("/")[-1]
        version, = [v for v in crds[doc["kind"]]["spec"]["versions"] if v["name"] == ver]
        jsonschema.Draft7Validator(version["schema"]["openAPIV3Schema"]).validate(doc)


def nginx(conf, body, root):
    for _, address, _ in HOSTS.values():
        for port in (80,443):
            body = body.replace(f"listen {address}:{port}", f"listen unix:{root}/edge-{port}.sock")
    text = f"pid {root}/test.pid; error_log stderr; events {{}} http {{ access_log off; client_body_temp_path {root}/body; proxy_temp_path {root}/proxy; fastcgi_temp_path {root}/fcgi; uwsgi_temp_path {root}/uwsgi; scgi_temp_path {root}/scgi; {body} }}"
    conf.write_text(text if body else conf.read_text().replace("listen 9443", f"listen unix:{root}/pod.sock"))
    subprocess.run([sys.argv[2], "-p", str(root), "-t", "-c", str(conf), "-e", "stderr"],
                   check=True, stdout=subprocess.DEVNULL)


def main(root):
    cache = Path(sys.argv[1]).resolve()
    settings = dict(address="192.168.1.254",port=5335,keys={e:e+".invalid" for e in HOSTS},
                    backends=dict(dev="172.21.0.2:32211",qa="127.0.0.1:30443",prod="127.0.0.1:31443"))
    # Temporary, unrelated syntax fixture. No deployment material is used.
    subprocess.run(["openssl","req","-x509","-newkey","ec","-pkeyopt","ec_paramgen_curve:prime256v1",
                    "-nodes","-days","1","-subj","/CN=syntax.invalid","-keyout",str(root/"key"),
                    "-out",str(root/"cert")],check=True,stderr=subprocess.DEVNULL)
    mirrors = {}
    published = set()
    for env, (_, ip, _) in HOSTS.items():
        out = root/env
        build(env,cache,out,settings)
        cms = read(out/"manager.yaml")
        certs = read(out/"certificates.yaml")
        digest=hashlib.sha256(ssl.PEM_cert_to_DER_cert((root/"cert").read_text())).hexdigest()
        issuer=private_acme.attach(out/"issuer.template.json",root/"cert",digest)
        validate_crs(cms,certs+[issuer])
        acme=issuer["spec"]["acme"]
        assert "ca" not in issuer["spec"] and acme["caBundle"]
        assert acme["solvers"][0]["dns01"]["rfc2136"]["tsigKeyName"]==f"cert-manager-{env}-key"
        assert "root_ca.key" not in (out/"step.yaml").read_text()
        assert "step-ca-signer" in (out/"step.yaml").read_text()
        assert "127.0.0.1" in (out/"certbot-private.ini").read_text()
        assert "letsencrypt.org" in (out/"certbot-public.ini").read_text()
        try:
            private_acme.attach(out/"issuer.template.json",root/"cert","0"*64)
        except ValueError:
            pass
        else:
            raise AssertionError("accepted wrong CA")
        records = read(out/"records.yaml")
        for phase in ("preview","enabled"):
            dns = read(out/f"dns-{phase}.yaml")
            validate_crs(dns,records)
            dep, = [x["spec"] for x in dns if x["kind"]=="Deployment"]
            assert dep["replicas"] == int(phase=="enabled")
            c = dep["template"]["spec"]["containers"][0]
            assert c["env"][0]["valueFrom"]["secretKeyRef"]["name"] == f"external-dns-{env}-tsig"
            assert {"--policy=create-only","--source=crd","--namespace=external-dns",
                    "--managed-record-types=A","--domain-filter=int.aethericforge.ca",
                    "--provider=rfc2136","--txt-prefix=edns-%{record_type}-",
                    f"--txt-owner-id=aetheric-forge-{env}-private"} <= set(c["args"])
        grants = (out/"grants.review").read_text().splitlines()
        assert len(grants)==len(records)*2
        for record in records:
            ep, = record["spec"]["endpoints"]
            n = ep["dnsName"]
            assert n not in published and n in dynamic(env)
            assert ep["targets"] == [ip] and ep["recordType"]=="A"
            assert f"grant {env}.invalid name edns-a-{n}. TXT;" in grants
            published.add(n)
        routes = read(out/"routes.yaml")
        assert len(routes)==14 and "nginx.ingress" not in str(routes)
        edge = (out/"edge.conf").read_text()
        mirrors[env] = edge.replace(f"/etc/letsencrypt/forge-{env}-private/live/edge-{env}/fullchain.pem",str(root/"cert")).replace(
            f"/etc/forge/{env}/root.pem",str(root/"cert")).replace(f"/etc/letsencrypt/forge-{env}-private/live/edge-{env}/privkey.pem",str(root/"key"))
        for app,(ns,svc,port,secret,http) in APPS.items():
            host = fqdn(env,app)
            assert f"proxy_ssl_name {host};" in edge
            t,r = [x["spec"] for x in routes if x["metadata"]["name"]=="local-"+app]
            assert t == dict(serverName=host,rootCAsSecrets=[CA+"-trust"],insecureSkipVerify=False)
            b, = r["routes"][0]["services"]
            assert b["scheme"]=="https" and b["port"]==(port or 9443) and b["serversTransport"]=="local-"+app
            assert r["tls"]["secretName"]==secret
            assert any(x["spec"]["secretName"]==secret and host in x["spec"]["dnsNames"] for x in certs)
            if http:
                w = dict(kind="Deployment",metadata=dict(namespace=ns),
                         spec=dict(template=dict(metadata=dict(labels={"app":app}),spec={})))
                service = dict(kind="Service",metadata=dict(namespace=ns,name=svc),spec=dict(selector={"app":app}))
                cfg,s,_ = transform(app,w,service)
                assert s["metadata"]["name"]==b["name"]
                conf = root/"origin.conf"
                conf.write_text(cfg["data"]["nginx.conf"].replace("/tmp/",str(root)+"/").replace("/tls/tls.crt",str(root/"cert")).replace(
                    "/tls/tls.key",str(root/"key")))
                nginx(conf,"",root)
        if env!="dev":
            role, binding = read(out/"operator.yaml")
            assert binding["subjects"][0]["name"]=="k8s-"+env
            assert all(set(x["verbs"])=={"get","list"} for x in role["rules"])
        print(env, len(certs),"Certificates,",len(records),"A records, routes and both DNS modes OK")
    assert len(published)==14
    nginx(root/"dev.conf",mirrors["dev"],root)
    nginx(root/"hermes.conf",mirrors["qa"]+mirrors["prod"],root)
    for field, key, value in (("keys","qa","prod.invalid"),("backends","qa","127.0.0.1:31443"),
                              ("backends","prod","172.19.0.3:30255")):
        bad=copy.deepcopy(settings)
        bad[field][key]=value
        try:
            build("qa",cache,root/"invalid",bad)
        except ValueError:
            continue
        raise AssertionError("unsafe configuration accepted")
    print("Forwarding syntax and negative isolation checks OK")


if __name__ == "__main__":
    check(__debug__, "do not disable assertions")
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp))
