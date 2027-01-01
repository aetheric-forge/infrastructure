"""Pinned local Helm/Kustomize inputs. Only the explicit fetch command uses the network."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen, Request

import yaml

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT / "clusters/k3d/sources.json").read_text())
LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def documents(text):
    return [x for x in yaml.load_all(text, Loader=LOADER) if x]


def source(name):
    return documents((ROOT / "platform" / (name + ".yaml")).read_text())


def verified(path, name):
    if hashlib.sha256(path.read_bytes()).hexdigest() != LOCK[name]["sha256"]:
        raise ValueError("invalid pinned artifact " + name)


def fetch(cache):
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, item in LOCK.items():
        path = cache / name
        if not path.exists():
            with tempfile.NamedTemporaryFile(dir=cache) as handle:
                request = Request(
                              item["url"],
                              headers={"User-Agent": "AethericForge-SourceFetcher/1.0"}
                          )
                with urlopen(request, timeout=90) as response:
                    handle.write(response.read())
                handle.flush()
                verified(Path(handle.name), name)
                path.write_bytes(Path(handle.name).read_bytes())
        verified(path, name)


def merge(base, changes):
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge(base[key], value)
        else:
            base[key] = value
    return base


CLUSTER = {"Namespace", "ClusterRole", "ClusterRoleBinding", "CustomResourceDefinition",
           "ValidatingWebhookConfiguration", "MutatingWebhookConfiguration", "IngressClass",
           "APIService", "PriorityClass", "PodSecurityPolicy", "ValidatingAdmissionPolicy",
           "ValidatingAdmissionPolicyBinding"}


class Inputs:
    def __init__(self, cache):
        self.cache = cache.resolve()
        for name in LOCK:
            verified(self.cache / name, name)

    def helm(self, component, changes=None, *, release=None, reset=False, version=None):
        chart = source(component + "/base/kustomization")[0]["helmCharts"][0]
        version = version or chart.get("version", "1.24.0")
        name = chart["name"] + "-" + version + ".tgz"
        if name not in LOCK:
            raise ValueError("unpinned chart")
        values = merge({} if reset else chart.get("valuesInline", {}), changes or {})
        namespace = chart["namespace"]
        cmd = ["helm", "template", release or chart["releaseName"], str(self.cache / name),
               "--namespace", namespace, "--kube-version", "1.34.0", "--include-crds",
               "--skip-tests", "--values", "-"]
        result = subprocess.run(cmd, input=json.dumps(values), text=True, capture_output=True,
                                timeout=90, check=True)
        objects = documents(result.stdout)
        for obj in objects:
            if obj["kind"] not in CLUSTER:
                obj["metadata"].setdefault("namespace", namespace)
        return objects

    def operators(self, *, qa=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with tarfile.open(self.cache / "mongo.tgz") as archive:
                for member in archive:
                    if member.isfile() and "/config/" in member.name and member.name.endswith(".yaml"):
                        archive.extract(member, root, filter="data")
            result = {}
            for operator, namespace in (("forge-mongo", "forge-mongo"), ("rabbitmq", "rabbitmq-system"),
                                        ("keycloak", "keycloak-system")):
                variant = "qa" if qa and operator == "keycloak" else "base"
                spec = source(f"operators/{operator}/{variant}/kustomization")[0]
                files = []
                for url in spec["resources"]:
                    if url == "namespace.yaml":
                        continue
                    if operator == "forge-mongo":
                        files.append(str(next(root.glob("*/config/default")).relative_to(root)))
                    else:
                        filename = next(k for k, v in LOCK.items() if v["url"] == url)
                        (root / filename).write_bytes((self.cache / filename).read_bytes())
                        files.append(filename)
                spec["resources"] = files
                (root / "kustomization.yaml").write_text(yaml.safe_dump(spec))
                build = subprocess.run(["kustomize", "build", str(root)], capture_output=True,
                                       text=True, timeout=60, check=True)
                result[operator] = [x for x in documents(build.stdout) if x["kind"] != "Namespace"]
                for item in result[operator]:
                    if item["kind"] in ("ClusterRoleBinding", "RoleBinding"):
                        for subject in item.get("subjects", []):
                            if subject["kind"] == "ServiceAccount" and operator == "keycloak":
                                subject["namespace"] = namespace
            return result


if __name__ == "__main__":
    fetch(Path(sys.argv[1]))
