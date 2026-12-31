"""Persistent k3d profiles. No operation in this module mutates Kubernetes."""
import argparse
import fcntl
import json
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import re
import subprocess
import tempfile
import sys
import storage
from urllib.parse import urlsplit
from uuid import UUID

TARGETS = {"dev": ("vulcan", "dev"), "qa": ("hermes", "qa"), "prod": ("hermes", "main")}
DOMAIN = "aethericforge.ca"
PRIVATE = "int." + DOMAIN
ROOT = Path(__file__).resolve().parents[1]
NAME = r"[A-Za-z0-9][A-Za-z0-9._-]*"


class ProfileError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise ProfileError(message)


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "duplicate configuration field")
    return data


def read(path):
    require(path.is_file() and not path.is_symlink(), "missing or unsafe input file")
    data = json.loads(path.read_text(), object_pairs_hook=unique)
    require(type(data) is dict, "expected a JSON object")
    return data


def fields(data, names):
    require(type(data) is dict and set(data) == set(names.split()),
            "expected exactly these fields: " + names)


def dns(value):
    require(isinstance(value, str) and len(value) <= 253 and all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in value.split(".")), "invalid DNS host")


def validate_shared(data):
    fields(data, "dns_host nfs_host ldap_uri")
    dns(data["dns_host"])
    require(data["nfs_host"] == storage.SERVER, "expected Erwin NFS host, amend shared profile")
    uri = data["ldap_uri"]
    require(re.fullmatch(r"ldaps?://[a-z0-9.-]+(:[0-9]+)?", uri), "invalid LDAP endpoint")
    endpoint = urlsplit(uri)
    dns(endpoint.hostname)
    require(endpoint.port != 0, "invalid LDAP port")


def validate(env, data):
    fields(data, "target settings secret_files")
    t, settings, refs = data["target"], data["settings"], data["secret_files"]
    fields(t, "host context kubeconfig server kube_system_uid")
    require(t["host"] == TARGETS[env][0], "wrong host for environment")
    require(re.fullmatch(NAME, t["context"]), "invalid context")
    require(re.fullmatch(r"https://[a-z0-9.-]+:[1-9][0-9]*", t["server"]), "expected HTTPS API with port")
    url = urlsplit(t["server"])
    dns(url.hostname)
    require(url.port and str(UUID(t["kube_system_uid"])) == t["kube_system_uid"], "invalid cluster UID")
    fields({k:v for k,v in settings.items() if k not in ("private_lb_ips","velero_ttl_hours")},
           "public_dns public_acme")
    ips = settings.get("private_lb_ips", [])
    require(isinstance(ips,list) and len(ips)==len(set(ips)), "invalid or repeated private address")
    for ip in ips:
        require(isinstance(ip, str) and any(IPv4Address(ip) in IPv4Network(network)
                for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")),
                "private pool needs approved LAN addresses")
    ttl = settings.get("velero_ttl_hours",720)
    require(type(ttl) is int and ttl > 0, "invalid backup TTL")
    require(type(settings["public_dns"]) is bool and settings["public_acme"] in
            ("disabled", "staging", "production"), "invalid public DNS or ACME setting")
    fields(refs, "external_dns_tsig cert_manager_tsig ldap_bind cloudflare_dns cloudflare_acme")
    for key, path in refs.items():
        if path is None and ((key == "cloudflare_dns" and not settings["public_dns"]) or
                             (key == "cloudflare_acme" and settings["public_acme"] == "disabled")):
            continue
        require(isinstance(path, str) and path.startswith("/"), "expected absolute secret file reference")
    for path in [t["kubeconfig"], *filter(None, refs.values())]:
        require(Path(path).is_absolute() and not Path(path).resolve().is_relative_to(ROOT),
                "keep credentials outside the checkout")


def derive(env, shared, data):
    prefix = "" if env == "prod" else env + "-"
    sso = prefix + "sso." + DOMAIN
    return dict(ENVIRONMENT=env, CLOUD="local", BRANCH=TARGETS[env][1],
                HOST=TARGETS[env][0], KUBE_CONTEXT=data["target"]["context"],
                PRIVATE_LB_IPS=data["settings"].get("private_lb_ips",[]),
                VELERO_TTL_HOURS=data["settings"].get("velero_ttl_hours",720),
                BASE_DOMAIN=DOMAIN, EXTERNAL_DOMAIN=DOMAIN, INTERNAL_DOMAIN=PRIVATE,
                SERVICE_PREFIX=prefix, SSO_HOST=sso, WEB_HOST=prefix + "www." + DOMAIN,
                ADMIN_HOST=prefix + "admin." + PRIVATE, KEYCLOAK_REALM=PRIVATE,
                KEYCLOAK_ISSUER="https://" + sso + "/realms/" + PRIVATE,
                INT_DNS_HOST=shared["dns_host"], **storage.contract(env, shared["nfs_host"]),
                LDAP_URI=shared["ldap_uri"],
                LDAP_STARTTLS=shared["ldap_uri"].startswith("ldap://"),
                PRIVATE_TXT_OWNER=f"aetheric-forge-{env}-private",
                PUBLIC_TXT_OWNER=f"aetheric-forge-{env}-public",
                PUBLIC_DNS=data["settings"]["public_dns"], PUBLIC_ACME=data["settings"]["public_acme"])


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        try:
            json.dump(data, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def private(path):
    p = Path(path)
    require(p.is_file() and not p.is_symlink() and p.stat().st_size and
            p.stat().st_uid == os.getuid() and not p.stat().st_mode & 0o077 and os.access(p, os.R_OK),
            "missing, empty or unsafe credential file")


def probe(target, context):
    require(context == target["context"], "explicit context differs from saved target")
    private(target["kubeconfig"])
    def kubectl(*args):
        cmd = ["kubectl", "--kubeconfig", target["kubeconfig"], "--context", context,
               "--request-timeout=10s", *args]
        return subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=20, text=True).stdout.strip()
    config = json.loads(kubectl("config", "view", "--minify", "-o", "json"), object_pairs_hook=unique)
    require(len(config["contexts"]) == len(config["clusters"]) == 1, "ambiguous kubeconfig")
    ctx, cluster = config["contexts"][0], config["clusters"][0]
    require(ctx["name"] == context and ctx["context"]["cluster"] == cluster["name"],
            "unexpected kubeconfig context")
    api = cluster["cluster"]
    require(api["server"] == target["server"] and not api.get("insecure-skip-tls-verify")
            and not api.get("proxy-url") and not api.get("tls-server-name"), "API or TLS mismatch")
    uid = kubectl("get", "namespace", "kube-system", "-o", "jsonpath={.metadata.uid}")
    require(uid == target["kube_system_uid"], "cluster UID mismatch")


def run(args):
    os.umask(0o077)
    root = args.directory.expanduser()
    require(root.is_absolute() and not root.is_symlink() and not root.resolve().is_relative_to(ROOT),
            "use a private absolute profile directory outside the checkout")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(root.stat().st_uid == os.getuid() and not root.stat().st_mode & 0o077, "unsafe profile directory")
    with (root / ".lock").open("a") as lock:
        exclusive = args.command == "save" or getattr(args, "operation", None) == "reconcile"
        fcntl.flock(lock, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        path = root / "profiles.json"
        if path.exists():
            private(path)
        registry = read(path) if path.exists() else {"shared": {}, "profiles": {}}
        fields(registry, "shared profiles")
        profiles = registry["profiles"]
        env = args.environment
        if args.command == "save":
            require((env in profiles) == args.amend, "use --amend only for an existing profile")
            source = read(args.input)
            fields(source, "shared profile")
            if profiles and registry["shared"] != source["shared"]:
                require(args.amend and args.replace_shared, "shared changes require --amend --replace-shared")
            registry["shared"] = source["shared"]
            profiles[env] = source["profile"]
        validate_shared(registry["shared"])
        require(env in profiles and set(profiles) <= TARGETS.keys(), "unknown or missing profile")
        seen = set()
        for name, data in profiles.items():
            validate(name, data)
            for ip in data["settings"].get("private_lb_ips",[]):
                require(ip not in seen, "overlapping private load balancer pools")
                seen.add(ip)
            for key in ("context", "kube_system_uid"):
                item = (key, data["target"][key])
                require(item not in seen, "duplicate cluster context or UID")
                seen.add(item)
        data = profiles[env]
        target = data["target"]
        require(args.context == target["context"], "wrong context for environment")
        if args.command == "save":
            write(path, registry)
            print("Saved profile. Live identity has not been checked.")
            return
        values = derive(env, registry["shared"], data)
        if args.command == "platform":
            import k3d_platform
            args.refs = data["secret_files"]
            k3d_platform.run(args,root,values,target)
            return
        if args.command == "storage":
            storage_output(args, root, values, target)
            return
        if args.command == "check":
            probe(target, args.context)
            print(env, target["host"], args.context, target["server"], target["kube_system_uid"], flush=True)
            for ref in data["secret_files"].values():
                if ref is not None:
                    private(ref)
            print("Target matched and referenced files present. Service checks still required.")
        elif args.command == "render":
            # A unique directory for each invocation prevents parallel jobs sharing files.
            directory = Path(tempfile.mkdtemp(prefix=env+"-", dir=root))
            write(directory / "derived.json", values)
            write(directory / "storage-plan.json", [storage.record(values, w) for w in storage.VOLUMES])
            print(directory)
        else:
            print(json.dumps(values, indent=2, sort_keys=True))
        if values["PUBLIC_ACME"] == "disabled":
            print("WARNING: supply trusted SSO/Web certificates before deployment.", file=sys.stderr)


def storage_output(args, root, values, target):
    workload = args.workload
    if args.state == "template":
        require(args.mount is None, "template is offline")
        template = storage.record(values, workload)
        if getattr(args, "hermes_step", False):
            require(workload == "step-ca", "Hermes local storage is for Step CA only")
            template = storage.hermes_step(values)
        print(json.dumps(template, indent=2))
        return
    require(args.mount is not None, "provide the previously mounted environment export")
    path = root / values["RECOVERY_DIRECTORY"] / (workload + ".json")
    require(path.resolve().is_relative_to(root.resolve()) and not path.parent.is_symlink()
            and not path.parent.parent.is_symlink(), "unsafe recovery directory")
    private(path)
    saved = read(path)
    storage.validate(values, workload, saved, args.state)
    probe(target, args.context)
    storage.mount(args.mount, saved)
    storage.inspect(args.mount, saved)
    storage.mount(args.mount, saved)
    output = Path(tempfile.mkdtemp(prefix=values["ENVIRONMENT"]+"-"+workload+"-", dir=root))
    write(output / "record.json", saved)
    if workload == "step-ca":
        write(output / "step-ca-patch.json", storage.step_patch(saved))
    if workload == "seaweedfs":
        write(output / "seaweedfs-values.json", storage.seaweed_values(saved))
    write(output / "bindings.json", dict(apiVersion="v1", kind="List", items=storage.manifests(saved)))
    print(output)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--directory", type=Path, default=Path.home()/".config/aetheric-forge/infrastructure")
    parser.add_argument("--environment", required=True, choices=TARGETS)
    parser.add_argument("--context", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    save = commands.add_parser("save", allow_abbrev=False)
    save.add_argument("--input", type=Path, required=True)
    save.add_argument("--amend", action="store_true")
    save.add_argument("--replace-shared", action="store_true")
    commands.add_parser("show")
    commands.add_parser("render")
    commands.add_parser("check")
    platform = commands.add_parser("platform", allow_abbrev=False)
    platform.add_argument("operation", choices=("render","reconcile"))
    platform.add_argument("--cache",type=Path,required=True)
    platform.add_argument("--bindings", action="append",type=Path)
    platform.add_argument("--component")
    platform.add_argument("--mount",type=Path)
    platform.add_argument("--approved-uid")
    bind = commands.add_parser("storage", allow_abbrev=False)
    bind.add_argument("state", choices=("template", "new", "retained"))
    bind.add_argument("workload", choices=storage.VOLUMES)
    bind.add_argument("--mount", type=Path)
    bind.add_argument("--hermes-step", action="store_true")
    try:
        run(parser.parse_args())
    except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(1, "Profile rejected: " + (str(exc) if isinstance(exc, (ProfileError, storage.StorageError)) else
                    "invalid input, inaccessible file or kubectl failure") + "\n")


if __name__ == "__main__":
    main()
