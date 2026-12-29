"""Transform a reviewed workload and its Service offline. No cluster access."""
import argparse
from pathlib import Path
import yaml
from render import APPS, check, dump, obj


def transform(app, workload, service):
    ns, name, _, _, port = APPS[app]
    check(port and service["kind"] == "Service" and service["metadata"]["name"] == name,
          "wrong Service or native TLS backend")
    check(all(x["metadata"]["namespace"] == ns for x in (workload, service)), "wrong namespace")
    check(workload["kind"] in ("Deployment", "StatefulSet", "RabbitmqCluster"), "workload kind")
    selector = service["spec"]["selector"]
    check(selector, "empty Service selector")
    spec = workload["spec"]
    if workload["kind"] == "RabbitmqCluster":
        check(app == "rabbitmq" and workload["metadata"]["name"] == "rabbitmq", "wrong operator")
        spec = spec.setdefault("override", {}).setdefault("statefulSet", {}).setdefault("spec", {})
        template = spec.setdefault("template", {})
    else:
        template = spec["template"]
        check(all(template["metadata"]["labels"].get(k) == v for k,v in selector.items()), "selector")
    pod = template.setdefault("spec", {})
    cname = "local-" + app + "-origin"
    check(not any(c["name"] == "origin-tls" for c in pod.get("containers", [])), "already wrapped")
    conf = f"""pid /tmp/nginx.pid;
error_log stderr;
events {{}}
http {{
    access_log off;
    client_body_temp_path /tmp/body;
    proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fcgi;
    uwsgi_temp_path /tmp/uwsgi;
    scgi_temp_path /tmp/scgi;
    server {{
        listen 9443 ssl;
        ssl_certificate /tls/tls.crt;
        ssl_certificate_key /tls/tls.key;
        client_max_body_size 0;
        location / {{
            proxy_pass http://127.0.0.1:{port};
            proxy_http_version 1.1;
            proxy_set_header Host $http_host;
            proxy_set_header X-Forwarded-Proto https;
            proxy_set_header Connection "";
            proxy_buffer_size 16k;
            proxy_buffers 8 16k;
            proxy_buffering off;
            proxy_request_buffering off;
        }}
    }}
}}
"""
    config = obj("v1","ConfigMap",cname,ns,data={"nginx.conf":conf})
    pod.setdefault("volumes", []).extend([
        dict(name="origin-config", configMap={"name":cname}),
        dict(name="origin-cert", secret={"secretName":cname}),
        dict(name="origin-temp", emptyDir={})])
    mounts = [dict(name="origin-"+k, mountPath=v, readOnly=k!="temp")
              for k,v in (("config","/conf"),("cert","/tls"),("temp","/tmp"))]
    # Reload only on projected Secret rotation. The old worker drains active connections.
    command = """set -eu
revision=$(readlink /tls/..data)
nginx -c /conf/nginx.conf -g 'daemon off;' &
pid=$!
trap 'kill -QUIT "$pid"; wait "$pid"; exit' TERM INT
while kill -0 "$pid" 2>/dev/null; do
    sleep 15 &
    wait $!
    current=$(readlink /tls/..data)
    if [ "$revision" != "$current" ]; then
        nginx -t -c /conf/nginx.conf && kill -HUP "$pid" && revision=$current
    fi
done
wait "$pid"
"""
    pod.setdefault("containers", []).append(dict(name="origin-tls",image="nginx:1.28.3-alpine",
        command=["/bin/sh","-c",command],volumeMounts=mounts,
        ports=[dict(name="origin-tls",containerPort=9443)],
        readinessProbe=dict(tcpSocket=dict(port=9443)),
        securityContext=dict(runAsNonRoot=True,runAsUser=101,allowPrivilegeEscalation=False,
                             readOnlyRootFilesystem=True,capabilities={"drop":["ALL"]})))
    secure = obj("v1","Service",name+"-secure",ns,
                 spec=dict(selector=selector,ports=[dict(name="https",port=9443,targetPort=9443)]))
    return [config, secure, workload]


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("app", choices=["www","admin","console","rabbitmq"])
    for field in ("workload","service","output"):
        cli.add_argument(field,type=Path)
    a = cli.parse_args()
    check(not a.output.exists(), "refusing to overwrite")
    dump(a.output, transform(a.app,yaml.safe_load(a.workload.read_text()),yaml.safe_load(a.service.read_text())))
