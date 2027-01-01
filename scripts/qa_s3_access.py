"""Read-only Phase 5 checks for the enrolled Hermes QA cluster."""
import argparse
import base64
import configparser
import json
import subprocess
import sys

UID = "52d6732c-64bc-49e1-ae06-6682fdc50ecd"
PREFIX = {"forge-db": "forge-db/", "velero": "clusters/qa/"}
SECRETS = {"forge-db": "forge-db-backup-s3", "velero": "cloud-credentials"}


def get(kind, name, namespace=None, output="name"):
    cmd = ["kubectl", "--context=k3d-aetheric-qa", "get", kind, name, "-o", output]
    if namespace:
        cmd.extend(["-n", namespace])
    return subprocess.run(cmd, check=True, capture_output=True, text=True,
                          timeout=15).stdout.strip()


def inventory():
    if get("namespace", "kube-system", output="jsonpath={.metadata.uid}") != UID:
        raise ValueError("cluster mismatch")
    ready = True
    for ns, kind, name in [("seaweedfs", "pvc", "seaweedfs-all-in-one-data"),
                           ("seaweedfs", "secret", "seaweedfs-s3-config"),
                           *[(ns, "secret", name) for ns, name in SECRETS.items()]]:
        try:
            if kind == "pvc":
                ok = get(kind, name, ns, "jsonpath={.status.phase}") == "Bound"
            else:
                ok = bool(get(kind, name, ns))
        except subprocess.CalledProcessError:
            ok = False
        print(ns, kind, name, "OK" if ok else "unconfirmed")
        ready &= ok
    return ready


def credentials(ns):
    data = json.loads(get("secret", SECRETS[ns], ns, "json"))["data"]

    def decode(key):
        return base64.b64decode(data[key], validate=True).decode()

    if ns == "forge-db":
        return decode("access-key-id"), decode("secret-access-key")
    ini = configparser.ConfigParser(interpolation=None)
    ini.read_string(decode("cloud"))
    return ini["default"]["aws_access_key_id"], ini["default"]["aws_secret_access_key"]


def probe(clients):
    from botocore.exceptions import ClientError
    for owner, client in clients.items():
        for bucket, prefix in PREFIX.items():
            try:
                result = client.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=1)
            except ClientError as error:
                if (owner == bucket or error.response["Error"]["Code"] != "AccessDenied"
                        or error.response["ResponseMetadata"]["HTTPStatusCode"] != 403):
                    raise
            else:
                if owner != bucket:
                    raise ValueError("cross-bucket listing allowed")
                if not result.get("Contents"):
                    print(bucket, "prefix empty, repository identity unverified")
            print(owner, bucket, "listed" if owner == bucket else "denied")


def signed(ca):
    import boto3
    from botocore.config import Config
    keys = {ns: credentials(ns) for ns in SECRETS}
    if not all(k and s for k, s in keys.values()) or len({k for k, s in keys.values()}) != 2:
        raise ValueError("require distinct scoped credentials")
    config = Config(signature_version="s3v4", s3={"addressing_style": "path"},
                    retries={"max_attempts": 0}, connect_timeout=5, read_timeout=10)
    clients = {ns: boto3.client("s3", endpoint_url="https://qa-s3.int.aethericforge.ca",
                               region_name="us-east-1", verify=ca, config=config,
                               aws_access_key_id=k, aws_secret_access_key=s)
               for ns, (k, s) in keys.items()}
    probe(clients)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--signed", metavar="QA_CA_PEM", help="also test signed bucket listings")
    args = parser.parse_args()
    try:
        if not inventory():
            return 2
        if args.signed:
            signed(args.signed)
        print("Repository identity and restore approval remain pending.")
        return 0
    except Exception as error:
        print("QA S3 check stopped:", type(error).__name__, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
