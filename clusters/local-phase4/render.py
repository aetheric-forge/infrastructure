"""Offline only. Never reads kubeconfig or signing keys."""
import argparse
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import subprocess

import yaml
import private_acme
from step_storage import storage

ZONE = "int.aethericforge.ca"
CA = "forge-local-v2"
HOSTS = {
    "dev": ("vulcan", "192.168.1.240", "2a2df818-719f-496f-87c2-4c3da2fc5c5d"),
    "qa": ("hermes", "192.168.1.40", "52d6732c-64bc-49e1-ae06-6682fdc50ecd"),
    "prod": ("hermes", "192.168.1.40", "f159cafb-b368-41e6-91d4-d125bba1f372"),
}
# Namespace, Service, native HTTPS port, frontend Secret, loopback HTTP if needed.
APPS = {
    "www": ("aetheric-forge", "aethericforge-web", None, "aethericforge-web-tls", 8080),
    "sso": ("keycloak-system", "forge-keycloak-service", "https", "forge-keycloak-tls", None),
    "admin": ("aetheric-forge", "aethericforge-admin", None, "admin-tls", 8080),
    "s3": ("seaweedfs", "seaweedfs-all-in-one", 8334, "seaweedfs-s3-tls", None),
    "console": ("seaweedfs", "seaweedfs-console", None, "seaweedfs-console-tls", 4180),
    "argocd": ("argocd", "argocd-server", 443, "argocd-tls", None),
    "rabbitmq": ("rabbitmq", "rabbitmq", None, "rabbitmq-admin-tls", 15672),
}
CHARTS = {
    "external-dns-1.24.0.tgz": "ebd3e13e32fca4aabf9d07090cca8c4bf4f73bcc89e5254e5650388bdac2e34a",
    "cert-manager-v1.18.2.tgz": "daddf7af7b1f0eaaa10edd790aefa0bd8c2b07830febf659460d843217f5b3c5",
}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def fqdn(env, app):
    prefix = "" if env == "prod" else env + "-"
    zone = "aethericforge.ca" if app in ("www", "sso") else ZONE
    return prefix + app + "." + zone


def dynamic(env):
    return [fqdn(env, a) for a in APPS if a not in ("www", "sso")
            and (env, a) != ("prod", "admin")]


def obj(api, kind, name, ns=None, **fields):
    meta = dict(name=name)
    if ns:
        meta["namespace"] = ns
    return dict(apiVersion=api, kind=kind, metadata=meta, **fields)


def dump(path, docs):
    path.write_text(yaml.safe_dump_all(docs, sort_keys=False))


def helm(cache, name, ns, chart, values):
    archive = cache / chart
    check(hashlib.sha256(archive.read_bytes()).hexdigest() == CHARTS[chart], "chart digest")
    raw = subprocess.check_output(["helm", "template", name, str(archive), "-n", ns,
                                   "--include-crds", "-f", "-"],
                                  input=yaml.safe_dump(values), text=True)
    return [d for d in yaml.safe_load_all(raw) if d]


def dns(env, address, port, key, active):
    return dict(replicaCount=int(active), namespaced=True, sources=["crd"],
                provider={"name": "rfc2136"}, policy="create-only",
                registry="txt", txtPrefix="edns-%{record_type}-", txtOwnerId=f"aetheric-forge-{env}-private",
                domainFilters=[ZONE], managedRecordTypes=["A"],
                extraArgs=[f"--rfc2136-host={address}", f"--rfc2136-port={port}",
                           f"--rfc2136-zone={ZONE}", "--rfc2136-tsig-secret-alg=hmac-sha256",
                           f"--rfc2136-tsig-keyname={key}", "--rfc2136-tsig-axfr"],
                env=[dict(name="EXTERNAL_DNS_RFC2136_TSIG_SECRET",
                          valueFrom=dict(secretKeyRef=dict(name=f"external-dns-{env}-tsig",
                                                          key="tsig-secret")))])


def cert(ns, name, hosts):
    return obj("cert-manager.io/v1", "Certificate", name, ns,
               spec=dict(secretName=name, dnsNames=hosts, duration="720h", renewBefore="240h",
                         issuerRef=dict(name=CA, kind="ClusterIssuer"),
                         privateKey=dict(algorithm="ECDSA", size=256, rotationPolicy="Always"),
                         usages=["digital signature", "server auth"]))


def edge(host, ip, backend, env):
    # No production block is installed on Vulcan. Preserve the original signed Host.
    return f"""server {{
    listen {ip}:80;
    server_name {host};
    return 308 https://{host}$request_uri;
}}
server {{
    listen {ip}:443 ssl;
    server_name {host};
    if ($ssl_server_name != {host}) {{ return 421; }}
    ssl_certificate /etc/letsencrypt/forge-{env}-private/live/edge-{env}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/forge-{env}-private/live/edge-{env}/privkey.pem;
    client_max_body_size 0;
    location / {{
        proxy_pass https://{backend};
        proxy_ssl_server_name on;
        proxy_ssl_name {host};
        proxy_ssl_trusted_certificate /etc/forge/{env}/root.pem;
        proxy_ssl_verify on;
        proxy_ssl_verify_depth 2;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header Connection "";
        proxy_request_buffering off;
        proxy_buffering off;
        proxy_buffer_size 16k;
        proxy_buffers 8 16k;
        proxy_read_timeout 300s;
    }}
}}
"""


def build(env, cache, out, settings=None, profile=None):
    host, ip, uid = HOSTS[env]
    ready = settings is not None
    config = settings or dict(address="unconfirmed.invalid", port=5335,
                              keys={e: f"unconfirmed-{e}.invalid" for e in HOSTS},
                              backends=dict(dev="172.21.0.2:32211", qa="127.0.0.1:30443",
                                            prod="127.0.0.1:31443"))
    if profile is not None:
        from configure import validate
        validate(profile,env)
        config["address"],config["port"] = profile["address"],profile["port"]
        config["keys"][env] = profile["key"]
        config["backends"][env] = profile["backend"]
        ready = profile["enable"]
    check(set(config) == {"address", "port", "keys", "backends"}, "unexpected settings")
    keys, backends = config["keys"], config["backends"]
    check(set(keys) == set(backends) == set(HOSTS), "require all environment bindings")
    check(len({k.lower().rstrip(".") for k in keys.values()}) == 3, "TSIG key reuse")
    check(all(re.fullmatch(r"[A-Za-z0-9_-]+(?:[.][A-Za-z0-9_-]+)*[.]?", k)
              for k in keys.values()), "invalid key name")
    check(type(config["port"]) is int and 0 < config["port"] < 65536, "provider port")
    if ready:
        check(ipaddress.IPv4Address(config["address"]) in ipaddress.ip_network("192.168.1.0/24")
              and config["address"].split(".")[-1] not in ("0", "255"), "confirm LAN DNS IPv4")
        check(all("unconfirmed" not in k.lower() for k in ([keys[env]] if profile else keys.values())), "missing TSIG names")
    for e, target in backends.items():
        addr, p = target.split(":")
        check(re.fullmatch("[1-9][0-9]{3,4}", p) and 1024 <= int(p) <= 65535, "invalid backend port")
        check(addr == "127.0.0.1" or (e == "dev" and target == "172.21.0.2:32211"),
              "backend must be isolated")
    check(backends["qa"] != backends["prod"], "shared Hermes listener")
    out.mkdir(parents=True, exist_ok=False)
    (out/"identity.json").write_text(json.dumps(dict(host=host, environment=env, uid=uid)))
    namespaces = sorted({v[0] for v in APPS.values()} | {"step-ca", "cert-manager", "external-dns", "velero", "forge-db"})
    dump(out/"namespaces.yaml", [obj("v1","Namespace", n) for n in namespaces])
    manager = {"crds":{"enabled":True},"startupapicheck":{"enabled":False}}
    if env == "qa":
        # QA CoreDNS forwards the private zone to BIND on 5335. Direct NS
        # checks on port 53 hit Pi-hole's negative cache between orders.
        manager["extraArgs"] = ["--dns01-recursive-nameservers-only"]
    cm = helm(cache, "cert-manager", "cert-manager", "cert-manager-v1.18.2.tgz", manager)
    dump(out/"manager.yaml", cm)
    routes, certs, records, grants, fronts, edge_names = [], [], [], [], [], []
    for app, (ns, service, port, secret, http) in APPS.items():
        name = "local-" + app
        domain = fqdn(env, app)
        names = [domain]
        if env == "qa" and app == "www":
            names.append("qa.aethericforge.ca")
        if env == "prod" and app == "www":
            names.append("aethericforge.ca")
        certs.append(cert(ns, secret, names))
        upstream = {"s3":secret, "sso":secret, "argocd":"argocd-server-tls"}.get(app, name+"-origin")
        if upstream != secret:
            certs.append(cert(ns, upstream, [domain]))
        if http is not None:
            # Require TLS to the pod, even for HTTP-only legacy services.
            service += "-secure"
            port = 9443
        routes.append(obj("traefik.io/v1alpha1", "ServersTransport", name, ns,
                          spec=dict(serverName=domain, rootCAsSecrets=[CA+"-trust"],
                                    insecureSkipVerify=False)))
        routes.append(obj("traefik.io/v1alpha1", "IngressRoute", name, ns,
                          spec=dict(entryPoints=["websecure"], tls={"secretName":secret},
                                    routes=[dict(kind="Rule", match=" || ".join(f"Host(`{h}`)" for h in names),
                                                 services=[dict(name=service, port=port, scheme="https",
                                                                passHostHeader=True, serversTransport=name)])])))
        edge_names.extend(names)
        fronts.extend(edge(h, ip, backends[env], env) for h in names)
        if domain in dynamic(env):
            records.append(obj("externaldns.k8s.io/v1alpha1", "DNSEndpoint", name, "external-dns",
                               spec={"endpoints":[dict(dnsName=domain, recordType="A", targets=[ip])]}))
            grants.extend([f"grant {keys[env]} name {domain}. A;",
                           f"grant {keys[env]} name edns-a-{domain}. TXT;"])
    certs.append(cert("rabbitmq","rabbitmq-server-tls",
                      ["rabbitmq.rabbitmq.svc","rabbitmq.rabbitmq.svc.cluster.local",
                       "*.rabbitmq-nodes.rabbitmq.svc.cluster.local"]))
    names = [n for c in certs for n in c["spec"]["dnsNames"]]
    private_acme.profiles(out,env,edge_names)
    step = private_acme.step(names, storage.GROUP[env], ldap=host == "hermes")
    challenge_key = profile["challenge_key"] if profile else f"cert-manager-{env}-key"
    endpoint = f"{config['address']}:{config['port']}"
    if env == "qa":
        # Keep the service certificate in the Step policy, but do not submit
        # it to either DNS provider until service-name validation is ready.
        pending = [c for c in certs if c["metadata"]["name"] == "rabbitmq-server-tls"]
        from local_paths import paths
        jwk = paths()["FORGE_CONFIG_DIR"]/"qa-rabbitmq.jwk.json"
        active = profile is not None and jwk.is_file()
        if active:
            provisioner = json.loads(jwk.read_text())
            check(set(provisioner) == {"name","type","key","encryptedKey"} and
                  provisioner["type"] == "JWK" and provisioner["name"] == "rabbitmq-step" and
                  "d" not in provisioner["key"], "invalid RabbitMQ provisioner")
            spec = pending[0]["spec"]
            spec["issuerRef"] = dict(group="certmanager.step.sm",kind="StepIssuer",name="rabbitmq-step")
            provisioner.update(claims=dict(defaultTLSCertDuration="720h",maxTLSCertDuration="720h"),
                               policy=dict(x509=dict(allow=dict(dns=spec["dnsNames"]),allowWildcardNames=True)))
            ca_config = json.loads(step[0]["data"]["ca.json"])
            ca_config["authority"]["provisioners"].append(provisioner)
            step[0]["data"]["ca.json"] = json.dumps(ca_config,indent=2)
        else:
            dump(out/"rabbitmq-pending.yaml", pending)
        certs = [c for c in certs if c not in pending]
        check(set(edge_names) == {n for c in certs for n in c["spec"]["dnsNames"]},
              "unexpected QA certificate names")
        if active:
            certs.extend(pending)
    dump(out/"step.yaml", step)
    acme = private_acme.issuer(env,challenge_key,endpoint,names if env != "qa" else dynamic(env))
    if env == "qa":
        web = sorted(["qa.aethericforge.ca", fqdn(env, "www"), fqdn(env, "sso")])
        acme["spec"]["acme"]["solvers"].append(dict(
            selector=dict(dnsNames=web), dns01=dict(cloudflare=dict(
                apiTokenSecretRef=dict(name="cloudflare-qa-dns01", key="api-token")))))
    (out/"issuer.template.json").write_text(json.dumps(acme,indent=2))
    dump(out/"certificates.yaml", certs)
    dump(out/"routes.yaml", routes)
    dump(out/"records.yaml", records)
    (out/"edge.conf").write_text("".join(fronts))
    (out/"grants.review").write_text("\n".join(grants)+"\n")
    (out/"trust-namespaces").write_text("\n".join(namespaces)+"\n")
    for phase in ("preview", "enabled") if ready else ("preview",):
        values = dns(env, config["address"], config["port"], keys[env], phase == "enabled")
        resources = helm(cache,"dns-private","external-dns","external-dns-1.24.0.tgz",values)
        dump(out/f"dns-{phase}.yaml", resources)
    if env != "dev":
        operator = f"k8s-{env}"
        role = obj("rbac.authorization.k8s.io/v1","ClusterRole","forge-observer",
                   rules=[dict(apiGroups=[""],resources=["namespaces","pods","services"],verbs=["get","list"]),
                          dict(apiGroups=["apps"],resources=["deployments","statefulsets"],verbs=["get","list"]),
                          dict(apiGroups=["traefik.io"],resources=["ingressroutes"],verbs=["get","list"])])
        binding = obj("rbac.authorization.k8s.io/v1","ClusterRoleBinding","forge-observer",
                      roleRef=dict(apiGroup="rbac.authorization.k8s.io",kind="ClusterRole",name="forge-observer"),
                      subjects=[dict(kind="User",name=operator,apiGroup="rbac.authorization.k8s.io")])
        dump(out/"operator.yaml",[role,binding])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("env", choices=HOSTS)
    parser.add_argument("cache", type=Path)
    parser.add_argument("output", type=Path)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--approved-settings", type=Path)
    inputs.add_argument("--profile", type=Path)
    args = parser.parse_args()
    build(args.env, args.cache, args.output,
          json.loads(args.approved_settings.read_text()) if args.approved_settings else None,
          json.loads(args.profile.read_text()) if args.profile else None)
